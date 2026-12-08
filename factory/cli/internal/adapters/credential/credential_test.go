// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package credential_test

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/credential"
)

const (
	shimHeader   = "#!/bin/sh\n# tbhbdev gh-shim (tbhbdev install)\nexec python -m tbhbdev gh-shim \"$@\"\n"
	legacyHeader = "#!/bin/sh\n# tbhbdev alpha gh-shim (tbhbdev alpha install)\nexec python -m tbhbdev gh-shim \"$@\"\n"
	shimPadBytes = 512
)

type fakeRunner struct {
	err    error
	stdout string
	stderr string
	calls  []credential.Command
	envs   [][]string
	stdins []string
}

func (f *fakeRunner) Run(ctx context.Context, cmd credential.Command) error {
	f.calls = append(f.calls, cmd)
	f.envs = append(f.envs, slices.Clone(cmd.Env))

	if cmd.Stdin != nil {
		data, err := io.ReadAll(cmd.Stdin)
		if err != nil {
			return fmt.Errorf("read stdin: %w", err)
		}

		f.stdins = append(f.stdins, string(data))
	}

	err := ctx.Err()
	if err != nil {
		return fmt.Errorf("context error: %w", err)
	}

	writeErr := writeStream(cmd.Stdout, f.stdout)
	if writeErr != nil {
		return writeErr
	}

	writeErr = writeStream(cmd.Stderr, f.stderr)
	if writeErr != nil {
		return writeErr
	}

	return f.err
}

func writeStream(w io.Writer, text string) error {
	if w == nil || text == "" {
		return nil
	}

	_, err := io.WriteString(w, text)
	if err != nil {
		return fmt.Errorf("write stream: %w", err)
	}

	return nil
}

func writeGH(t *testing.T, dir, content string, mode os.FileMode) string {
	t.Helper()

	err := os.MkdirAll(dir, 0o750)
	if err != nil {
		t.Fatalf("mkdir %s: %v", dir, err)
	}

	path := filepath.Join(dir, "gh")

	err = os.WriteFile(path, []byte(content), 0o600)
	if err != nil {
		t.Fatalf("write %s: %v", path, err)
	}

	err = os.Chmod(path, mode)
	if err != nil {
		t.Fatalf("chmod %s: %v", path, err)
	}

	return path
}

func TestRealGHSkipsShimsAndNonExecutables(t *testing.T) {
	t.Parallel()

	root := t.TempDir()
	shimDir := filepath.Join(root, "shim")
	legacyDir := filepath.Join(root, "legacy")
	nonExecDir := filepath.Join(root, "nonexec")
	dirOnly := filepath.Join(root, "dironly")
	realDir := filepath.Join(root, "real")

	writeGH(t, shimDir, shimHeader, 0o755)
	writeGH(t, legacyDir, legacyHeader, 0o755)
	writeGH(t, nonExecDir, "#!/bin/sh\necho real\n", 0o644)

	err := os.MkdirAll(filepath.Join(dirOnly, "gh"), 0o750)
	if err != nil {
		t.Fatalf("mkdir dirOnly: %v", err)
	}

	realGH := writeGH(t, realDir, "#!/bin/sh\necho real\n", 0o755)

	pathVal := strings.Join(
		[]string{"", shimDir, legacyDir, nonExecDir, dirOnly, realDir},
		string(os.PathListSeparator),
	)

	got, err := credential.RealGH([]string{"PATH=" + pathVal})
	if err != nil {
		t.Fatalf("RealGH() error = %v", err)
	}

	if got != realGH {
		t.Fatalf("RealGH() = %q, want %q", got, realGH)
	}
}

func TestRealGHChecks512ByteBoundary(t *testing.T) {
	t.Parallel()

	root := t.TempDir()
	mark := "# tbhbdev gh-shim (tbhbdev install)"

	edgeShimDir := filepath.Join(root, "edge-shim")
	writeGH(t, edgeShimDir, strings.Repeat("x", shimPadBytes-len(mark))+mark, 0o755)

	pastEdgeDir := filepath.Join(root, "past-edge")
	pastEdgeGH := writeGH(t, pastEdgeDir, strings.Repeat("x", shimPadBytes-len(mark)+1)+mark, 0o755)

	got, err := credential.RealGH([]string{"PATH=" + edgeShimDir + string(os.PathListSeparator) + pastEdgeDir})
	if err != nil {
		t.Fatalf("RealGH() error = %v", err)
	}

	if got != pastEdgeGH {
		t.Fatalf("RealGH() = %q, want %q", got, pastEdgeGH)
	}
}

func TestRealGHMissingReturnsAuthRequired(t *testing.T) {
	t.Parallel()

	root := t.TempDir()
	shimDir := filepath.Join(root, "shim")
	writeGH(t, shimDir, shimHeader, 0o755)

	_, err := credential.RealGH([]string{"PATH=" + shimDir})
	if !errors.Is(err, credential.ErrAuthRequired) {
		t.Fatalf("RealGH() error = %v, want %v", err, credential.ErrAuthRequired)
	}
}

func TestTokenPassesSessionSettingsAndStripsShims(t *testing.T) {
	t.Parallel()

	root := t.TempDir()
	shimDir := filepath.Join(root, "shim")
	realDir := filepath.Join(root, "real")

	writeGH(t, shimDir, shimHeader, 0o755)
	realGH := writeGH(t, realDir, "#!/bin/sh\necho tok\n", 0o755)

	env := []string{
		"PATH=" + shimDir + string(os.PathListSeparator) + string(os.PathListSeparator) + realDir,
		"GH_CONFIG_DIR=" + filepath.Join(root, "gh-config"),
		"TBHB_GH_ROOT_SESSION=sess-1",
	}

	var runner fakeRunner

	runner.stdout = "test-token-value\n"

	token, err := credential.Token(context.Background(), &runner, env)
	if err != nil {
		t.Fatalf("Token() error = %v", err)
	}

	if token != "test-token-value" {
		t.Fatalf("Token() = %q, want %q", token, "test-token-value")
	}

	if len(runner.calls) != 1 {
		t.Fatalf("runner calls = %d, want 1", len(runner.calls))
	}

	call := runner.calls[0]
	if call.Path != realGH {
		t.Fatalf("call.Path = %q, want %q", call.Path, realGH)
	}

	wantArgs := []string{"auth", "token", "--hostname", "github.com"}
	if !slices.Equal(call.Args, wantArgs) {
		t.Fatalf("call.Args = %v, want %v", call.Args, wantArgs)
	}

	if !slices.Contains(runner.envs[0], "GH_CONFIG_DIR="+filepath.Join(root, "gh-config")) {
		t.Fatalf("GH_CONFIG_DIR missing from child env: %v", runner.envs[0])
	}

	if !slices.Contains(runner.envs[0], "GH_PROMPT_DISABLED=1") {
		t.Fatalf("GH_PROMPT_DISABLED=1 missing from child env: %v", runner.envs[0])
	}

	if !slices.Contains(runner.envs[0], "PATH="+realDir) {
		t.Fatalf("PATH should exclude shim dir and empty entries, got %v", runner.envs[0])
	}
}

func TestTokenRejectsEmptyOutputAndPreservesTimeout(t *testing.T) {
	t.Parallel()

	root := t.TempDir()
	realDir := filepath.Join(root, "real")
	writeGH(t, realDir, "#!/bin/sh\n", 0o755)
	env := []string{"PATH=" + realDir}

	var emptyRunner fakeRunner

	emptyRunner.stdout = "   \n"

	_, err := credential.Token(context.Background(), &emptyRunner, env)
	if !errors.Is(err, credential.ErrAuthRequired) {
		t.Fatalf("empty Token() error = %v, want %v", err, credential.ErrAuthRequired)
	}

	ctx, cancel := context.WithTimeout(context.Background(), time.Nanosecond)
	defer cancel()

	time.Sleep(time.Millisecond)

	var timeoutRunner fakeRunner

	timeoutRunner.stdout = "ignored-token\n"

	_, err = credential.Token(ctx, &timeoutRunner, env)
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("timed out Token() error = %v, want %v", err, context.DeadlineExceeded)
	}
}
