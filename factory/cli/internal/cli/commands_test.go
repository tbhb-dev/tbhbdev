// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const (
	guardCommand = "guard"
	memoryName   = "memory"
)

func runGuard(t *testing.T, args []string, stdin string) (int, string, string) {
	t.Helper()

	var stdout, stderr bytes.Buffer

	code := cli.Run(t.Context(), cli.Invocation{
		Args:        args,
		Stdin:       strings.NewReader(stdin),
		Stdout:      &stdout,
		Stderr:      &stderr,
		RunLog:      "",
		RunStampDir: "",
	}, cli.Commands())

	return code, stdout.String(), stderr.String()
}

func TestGuardMemoryIsRegistered(t *testing.T) {
	t.Parallel()

	for _, harness := range []string{"claude", "codex", "antigravity"} {
		t.Run(harness, func(t *testing.T) {
			t.Parallel()

			args := []string{guardCommand, memoryName, harness}

			code, stdout, stderr := runGuard(t, args, `{"tool_name":"add_ad_hoc_note"}`)
			if code != 0 || stderr != "" {
				t.Fatalf("exit = %d, stderr = %q; want 0 and empty stderr", code, stderr)
			}

			if harness != "antigravity" && !strings.Contains(stdout, "deny") {
				t.Errorf("stdout = %q, want a deny reply", stdout)
			}
		})
	}
}

func TestGuardMemoryRejectsBadArguments(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		{guardCommand}, {guardCommand, memoryName}, {guardCommand, memoryName, "nope"}, {guardCommand, "other", "claude"},
	} {
		code, _, stderr := runGuard(t, args, "{}")
		if code == 0 || !strings.Contains(stderr, "usage") {
			t.Errorf("args %v: exit = %d, stderr = %q; want failure with usage", args, code, stderr)
		}
	}
}
