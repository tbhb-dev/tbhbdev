// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

type hookResponse struct {
	Decision string   `json:"decision"`
	Args     []string `json:"args"`
}

type hookCase struct {
	name         string
	stdin        string
	wantDecision string
	wantCode     int
}

func e2eBinary(t *testing.T) string {
	t.Helper()

	if binary := os.Getenv("TBHBDEV_NEXT_E2E_BINARY"); binary != "" {
		return filepath.Join(os.Getenv("TEST_SRCDIR"), binary)
	}

	module, err := filepath.Abs("../..")
	if err != nil {
		t.Fatal(err)
	}

	out := filepath.Join(t.TempDir(), "tbhbdev-next-e2e.exe")

	//nolint:gosec // Test builds the fixture binary into a temporary directory when run outside Bazel.
	cmd := exec.CommandContext(t.Context(), "go", "-C", module, "build", "-o", out, "./cmd/tbhbdev-next-e2e")

	cmd.Env = append(os.Environ(), "GOWORK=off", "GOTOOLCHAIN=local")

	output, buildErr := cmd.CombinedOutput()
	if buildErr != nil {
		t.Fatalf("build fixture binary: %v\n%s", buildErr, output)
	}

	return out
}

func exitCodeOf(t *testing.T, err error) int {
	t.Helper()

	if err == nil {
		return 0
	}

	var exitErr *exec.ExitError
	if !errors.As(err, &exitErr) {
		t.Fatalf("run fixture binary: %v", err)
	}

	return exitErr.ExitCode()
}

func runHookCase(t *testing.T, binary string, wrapperArgs []string, test hookCase) {
	t.Helper()

	args := append([]string{"hook"}, wrapperArgs...)

	//nolint:gosec // Test runs the declared fixture binary path from Bazel runfiles or TempDir.
	cmd := exec.CommandContext(t.Context(), binary, args...)
	cmd.Stdin = strings.NewReader(test.stdin)

	var stdout, stderr bytes.Buffer

	cmd.Stdout = &stdout
	cmd.Stderr = &stderr

	gotCode := exitCodeOf(t, cmd.Run())
	if gotCode != test.wantCode {
		t.Errorf("exit = %d, want %d (stderr=%q)", gotCode, test.wantCode, stderr.String())
	}

	if stderr.Len() != 0 {
		t.Errorf("stderr = %q, want empty", stderr.String())
	}

	var resp hookResponse

	jsonErr := json.Unmarshal(stdout.Bytes(), &resp)
	if jsonErr != nil {
		t.Fatalf("decode stdout %q: %v", stdout.String(), jsonErr)
	}

	if resp.Decision != test.wantDecision {
		t.Errorf("decision = %q, want %q", resp.Decision, test.wantDecision)
	}

	if len(resp.Args) != len(wrapperArgs) {
		t.Fatalf("args = %q, want %q", resp.Args, wrapperArgs)
	}

	for i := range wrapperArgs {
		if resp.Args[i] != wrapperArgs[i] {
			t.Errorf("args[%d] = %q, want %q", i, resp.Args[i], wrapperArgs[i])
		}
	}
}

func TestHookProcess(t *testing.T) {
	t.Parallel()

	binary := e2eBinary(t)
	wrapperArgs := []string{"--help", "--unknown-flag", "--", "first", "second"}

	cases := []hookCase{
		{
			name:         "allow",
			stdin:        "allow\n",
			wantDecision: "allow",
			wantCode:     0,
		},
		{
			name:         "deny",
			stdin:        "deny\n",
			wantDecision: "deny",
			wantCode:     2,
		},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			runHookCase(t, binary, wrapperArgs, test)
		})
	}
}
