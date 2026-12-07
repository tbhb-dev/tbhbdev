// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package testkit

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/spf13/cobra"
	"github.com/spf13/pflag"
)

var (
	// ErrExcessDepth indicates a command exceeds the configured tree depth.
	ErrExcessDepth = errors.New("command tree exceeds maximum depth")
	// ErrDuplicateOperation indicates two commands claim the same operation or sibling name.
	ErrDuplicateOperation = errors.New("duplicate operation")
	// ErrFlagConflict indicates a shadowed flag, conflicting shorthand, or mismatched flag type.
	ErrFlagConflict = errors.New("conflicting flag")
)

type treeWalkState struct {
	ops, flagTypes map[string]string
	maxDepth       int
}

// CheckTree walks root and verifies depth limits, unique operations, and flag consistency.
func CheckTree(root *cobra.Command, maxDepth int) error {
	s := &treeWalkState{ops: map[string]string{}, flagTypes: map[string]string{}, maxDepth: maxDepth}

	return s.walk(root, 0, map[string]bool{}, map[string]bool{})
}

func (s *treeWalkState) walk(cmd *cobra.Command, depth int, inhNames, inhShort map[string]bool) error {
	if depth > 0 && (cmd.Name() == "help" || cmd.Name() == "completion") {
		return nil
	}

	if depth > s.maxDepth {
		return fmt.Errorf("%w: %s (%d > %d)", ErrExcessDepth, cmd.CommandPath(), depth, s.maxDepth)
	}

	if op := cmd.Annotations["operation"]; op != "" {
		if prev, ok := s.ops[op]; ok {
			return fmt.Errorf("%w: %q on %s and %s", ErrDuplicateOperation, op, prev, cmd.CommandPath())
		}

		s.ops[op] = cmd.CommandPath()
	}

	nextNames, nextShort, err := s.checkFlags(cmd, inhNames, inhShort)
	if err != nil {
		return err
	}

	for _, child := range cmd.Commands() {
		err = s.walk(child, depth+1, nextNames, nextShort)
		if err != nil {
			return err
		}
	}

	return nil
}

func (s *treeWalkState) checkFlags(
	cmd *cobra.Command,
	inhNames, inhShort map[string]bool,
) (map[string]bool, map[string]bool, error) {
	var firstErr error

	check := func(flag *pflag.Flag) {
		if firstErr != nil {
			return
		}

		if inhNames[flag.Name] || (flag.Shorthand != "" && inhShort[flag.Shorthand]) {
			firstErr = fmt.Errorf("%w: %s on %s", ErrFlagConflict, flag.Name, cmd.CommandPath())

			return
		}

		if prev, ok := s.flagTypes[flag.Name]; ok && prev != flag.Value.Type() {
			firstErr = fmt.Errorf("%w: %s type %s != %s", ErrFlagConflict, flag.Name, flag.Value.Type(), prev)

			return
		}

		s.flagTypes[flag.Name] = flag.Value.Type()
	}

	cmd.LocalNonPersistentFlags().VisitAll(check)
	cmd.PersistentFlags().VisitAll(check)

	if firstErr != nil {
		return nil, nil, firstErr
	}

	nextNames, nextShort := maps.Clone(inhNames), maps.Clone(inhShort)

	cmd.PersistentFlags().VisitAll(func(flag *pflag.Flag) {
		nextNames[flag.Name] = true
		if flag.Shorthand != "" {
			nextShort[flag.Shorthand] = true
		}
	})

	return nextNames, nextShort, nil
}

func runCobra(root *cobra.Command, args []string) (string, string, error) {
	var stdout, stderr bytes.Buffer

	root.SetOut(&stdout)
	root.SetErr(&stderr)
	root.SetArgs(args)

	err := root.Execute()
	if err != nil {
		return stdout.String(), stderr.String(), fmt.Errorf("execute %v: %w", args, err)
	}

	return stdout.String(), stderr.String(), nil
}

// AssertTypoSuggestion verifies a misspelled command fails with the suggestion and runs no handler.
func AssertTypoSuggestion(t *testing.T, root *cobra.Command, args []string, want string, ran *bool) {
	t.Helper()

	_, stderr, err := runCobra(root, args)
	if err == nil || *ran || !strings.Contains(stderr, want) {
		t.Fatalf("typo %v: err=%v ran=%v stderr=%q want %q", args, err, *ran, stderr, want)
	}
}

func assertGolden(t *testing.T, path, got string) {
	t.Helper()

	want, err := os.ReadFile(filepath.Clean(path))
	if err != nil || got != string(want) {
		t.Fatalf("golden %q: err=%v got=%q want=%q", path, err, got, string(want))
	}
}

// AssertStreamsGolden executes args and compares stdout and stderr against golden files.
func AssertStreamsGolden(t *testing.T, root *cobra.Command, args []string, stdoutGolden, stderrGolden string) {
	t.Helper()

	stdout, stderr, err := runCobra(root, args)
	if err != nil {
		t.Fatalf("command %v failed: %v", args, err)
	}

	assertGolden(t, stdoutGolden, stdout)

	if stderrGolden == "" && stderr != "" {
		t.Fatalf("command %v unexpected stderr: %q", args, stderr)
	}

	if stderrGolden != "" {
		assertGolden(t, stderrGolden, stderr)
	}
}

// AssertJSON parses data as a single JSON object with no trailing tokens.
func AssertJSON(t *testing.T, data []byte) map[string]any {
	t.Helper()

	var parsed map[string]any

	dec := json.NewDecoder(bytes.NewReader(data))

	err := dec.Decode(&parsed)
	if err != nil {
		t.Fatalf("parse JSON %q: %v", string(data), err)
	}

	var extra any

	err = dec.Decode(&extra)
	if !errors.Is(err, io.EOF) {
		t.Fatalf("trailing JSON in %q: %v", string(data), err)
	}

	return parsed
}

// AssertIdleStdin runs args with an open idle stdin pipe and fails if execution blocks past timeout.
func AssertIdleStdin(t *testing.T, root *cobra.Command, args []string, timeout time.Duration) {
	t.Helper()

	pipeReader, pipeWriter := io.Pipe()

	t.Cleanup(func() {
		for _, closer := range []io.Closer{pipeWriter, pipeReader} {
			closeErr := closer.Close()
			if closeErr != nil {
				t.Logf("close pipe: %v", closeErr)
			}
		}
	})

	ctx, cancel := context.WithTimeout(t.Context(), timeout)
	defer cancel()

	root.SetIn(pipeReader)
	root.SetOut(io.Discard)
	root.SetErr(io.Discard)
	root.SetArgs(args)

	done := make(chan error, 1)

	go func() { done <- root.ExecuteContext(ctx) }()

	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("idle stdin %v: %v", args, err)
		}
	case <-ctx.Done():
		t.Fatalf("idle stdin %v blocked after %s", args, timeout)
	}
}

// AssertDryRun executes args and verifies that zero side effects occurred.
func AssertDryRun(t *testing.T, root *cobra.Command, args []string, effects func() int) {
	t.Helper()

	before := effects()

	_, _, err := runCobra(root, args)
	if err != nil || effects() != before {
		t.Fatalf("dry-run %v: err=%v effects=%d->%d", args, err, before, effects())
	}
}

// AssertReplay executes args twice and verifies identical stdout and zero extra effects on replay.
func AssertReplay(t *testing.T, root *cobra.Command, args []string, effects func() int) {
	t.Helper()

	firstOut, _, err := runCobra(root, args)
	if err != nil {
		t.Fatalf("first run %v: %v", args, err)
	}

	afterFirst := effects()

	secondOut, _, err := runCobra(root, args)
	if err != nil || effects() != afterFirst || secondOut != firstOut {
		t.Fatalf("replay %v: err=%v effects=%d->%d match=%v", args, err, afterFirst, effects(), secondOut == firstOut)
	}
}
