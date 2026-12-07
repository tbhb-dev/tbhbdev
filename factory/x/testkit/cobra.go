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
	operations map[string]string
	flagTypes  map[string]string
	maxDepth   int
}

// CheckTree walks root and verifies depth limits, unique operations, and flag consistency.
func CheckTree(root *cobra.Command, maxDepth int) error {
	state := &treeWalkState{operations: map[string]string{}, flagTypes: map[string]string{}, maxDepth: maxDepth}

	return state.walk(root, 0, map[string]bool{}, map[string]bool{})
}

func isBuiltinSubtree(cmd *cobra.Command) bool {
	return cmd.Name() == "help" || cmd.Name() == "completion"
}

func (s *treeWalkState) walk(cmd *cobra.Command, depth int, inheritedNames, inheritedShort map[string]bool) error {
	if depth > 0 && isBuiltinSubtree(cmd) {
		return nil
	}

	if depth > s.maxDepth {
		return fmt.Errorf("%w: %s (depth %d > %d)", ErrExcessDepth, cmd.CommandPath(), depth, s.maxDepth)
	}

	err := s.checkOperations(cmd)
	if err != nil {
		return err
	}

	nextNames, nextShort, err := s.checkFlags(cmd, inheritedNames, inheritedShort)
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

func (s *treeWalkState) checkOperations(cmd *cobra.Command) error {
	if operation := cmd.Annotations["operation"]; operation != "" {
		if prev, exists := s.operations[operation]; exists {
			return fmt.Errorf("%w: %q on %s and %s", ErrDuplicateOperation, operation, prev, cmd.CommandPath())
		}

		s.operations[operation] = cmd.CommandPath()
	}

	seen := map[string]bool{}

	for _, child := range cmd.Commands() {
		if isBuiltinSubtree(child) {
			continue
		}

		for _, name := range append([]string{child.Name()}, child.Aliases...) {
			if seen[name] {
				return fmt.Errorf("%w: sibling %q under %s", ErrDuplicateOperation, name, cmd.CommandPath())
			}

			seen[name] = true
		}
	}

	return nil
}

func (s *treeWalkState) checkOneFlag(
	cmdPath string,
	flag *pflag.Flag,
	inheritedNames, inheritedShort map[string]bool,
	localShort map[string]string,
) error {
	if inheritedNames[flag.Name] {
		return fmt.Errorf("%w: --%s shadows ancestor flag on %s", ErrFlagConflict, flag.Name, cmdPath)
	}

	if flag.Shorthand != "" {
		if inheritedShort[flag.Shorthand] {
			return fmt.Errorf("%w: -%s shadows ancestor shorthand on %s", ErrFlagConflict, flag.Shorthand, cmdPath)
		}

		if prev, exists := localShort[flag.Shorthand]; exists && prev != flag.Name {
			return fmt.Errorf(
				"%w: -%s shared by --%s and --%s on %s",
				ErrFlagConflict,
				flag.Shorthand,
				prev,
				flag.Name,
				cmdPath,
			)
		}

		localShort[flag.Shorthand] = flag.Name
	}

	if prevType, exists := s.flagTypes[flag.Name]; exists && prevType != flag.Value.Type() {
		return fmt.Errorf(
			"%w: --%s type %s conflicts with %s on %s",
			ErrFlagConflict,
			flag.Name,
			flag.Value.Type(),
			prevType,
			cmdPath,
		)
	}

	s.flagTypes[flag.Name] = flag.Value.Type()

	return nil
}

func (s *treeWalkState) checkFlagSet(
	cmdPath string,
	flagSet *pflag.FlagSet,
	inheritedNames, inheritedShort map[string]bool,
	localShort map[string]string,
) error {
	var firstErr error

	flagSet.VisitAll(func(flag *pflag.Flag) {
		if firstErr == nil {
			firstErr = s.checkOneFlag(cmdPath, flag, inheritedNames, inheritedShort, localShort)
		}
	})

	return firstErr
}

func (s *treeWalkState) checkFlags(
	cmd *cobra.Command,
	inheritedNames, inheritedShort map[string]bool,
) (map[string]bool, map[string]bool, error) {
	cmdPath := cmd.CommandPath()
	localShort := map[string]string{}

	err := s.checkFlagSet(cmdPath, cmd.LocalNonPersistentFlags(), inheritedNames, inheritedShort, localShort)
	if err != nil {
		return nil, nil, err
	}

	err = s.checkFlagSet(cmdPath, cmd.PersistentFlags(), inheritedNames, inheritedShort, localShort)
	if err != nil {
		return nil, nil, err
	}

	nextNames := maps.Clone(inheritedNames)
	nextShort := maps.Clone(inheritedShort)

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
func AssertTypoSuggestion(t *testing.T, root *cobra.Command, args []string, wantSuggestion string, ran *bool) {
	t.Helper()

	_, stderr, err := runCobra(root, args)
	if err == nil || *ran || !strings.Contains(stderr, wantSuggestion) {
		t.Fatalf("typo %v: err=%v ran=%v stderr=%q want suggestion %q", args, err, *ran, stderr, wantSuggestion)
	}
}

// AssertGolden compares got against goldenPath.
func AssertGolden(t *testing.T, goldenPath, got string) {
	t.Helper()

	want, err := os.ReadFile(filepath.Clean(goldenPath))
	if err != nil {
		t.Fatalf("read golden %q: %v", goldenPath, err)
	}

	if got != string(want) {
		t.Fatalf("golden mismatch for %q:\ngot:\n%s\nwant:\n%s", goldenPath, got, string(want))
	}
}

// AssertStreamsGolden executes args and compares stdout and stderr against golden files.
// When stderrGolden is empty, stderr must be empty.
func AssertStreamsGolden(t *testing.T, root *cobra.Command, args []string, stdoutGolden, stderrGolden string) {
	t.Helper()

	stdout, stderr, err := runCobra(root, args)
	if err != nil {
		t.Fatalf("command %v failed: %v", args, err)
	}

	AssertGolden(t, stdoutGolden, stdout)

	if stderrGolden == "" {
		if stderr != "" {
			t.Fatalf("command %v wrote unexpected stderr: %q", args, stderr)
		}

		return
	}

	AssertGolden(t, stderrGolden, stderr)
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
		t.Fatalf("unexpected trailing JSON token in %q: %v", string(data), err)
	}

	return parsed
}

// AssertIdleStdin runs args with an open idle stdin pipe and fails if execution blocks past timeout.
func AssertIdleStdin(t *testing.T, root *cobra.Command, args []string, timeout time.Duration) {
	t.Helper()

	pipeReader, pipeWriter := io.Pipe()

	t.Cleanup(func() {
		for _, closer := range []io.Closer{pipeWriter, pipeReader} {
			err := closer.Close()
			if err != nil {
				t.Logf("close idle stdin: %v", err)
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
			t.Fatalf("command %v with idle stdin failed: %v", args, err)
		}
	case <-ctx.Done():
		t.Fatalf("command %v blocked on idle stdin after %s", args, timeout)
	}
}

// AssertDryRun executes args and verifies that zero side effects occurred.
func AssertDryRun(t *testing.T, root *cobra.Command, args []string, effects func() int) {
	t.Helper()

	before := effects()

	_, _, err := runCobra(root, args)
	if err != nil || effects() != before {
		t.Fatalf("dry-run %v: err=%v effects %d -> %d", args, err, before, effects())
	}
}

// AssertReplay executes args twice and verifies identical stdout and zero extra effects on replay.
func AssertReplay(t *testing.T, root *cobra.Command, args []string, effects func() int) {
	t.Helper()

	firstOut, _, err := runCobra(root, args)
	if err != nil {
		t.Fatalf("first run %v failed: %v", args, err)
	}

	afterFirst := effects()

	secondOut, _, err := runCobra(root, args)
	if err != nil || effects() != afterFirst || secondOut != firstOut {
		t.Fatalf("replay %v: err=%v effects=%d->%d match=%v", args, err, afterFirst, effects(), secondOut == firstOut)
	}
}
