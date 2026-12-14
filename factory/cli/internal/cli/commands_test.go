// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const (
	guardCommand = "guard"
	memoryName   = "memory"
	createName   = "create"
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

func TestMemoryCreateRecordsTheNoteTheGuardNames(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)

	dir := filepath.Join(home, ".tbhbdev", "memory", "pending")

	code, stdout, stderr := runGuard(t, []string{memoryName, createName}, "Keep PRs small.\n")
	if code != 0 || stderr != "" {
		t.Fatalf("exit = %d, stderr = %q; want 0 and empty stderr", code, stderr)
	}

	files, err := os.ReadDir(dir)
	if err != nil || len(files) != 1 || files[0].Name() != strings.TrimSpace(stdout)+".json" {
		t.Fatalf("store = %v (%v), want one record named after the printed ID %q", files, err, stdout)
	}

	code, _, stderr = runGuard(t, []string{memoryName, createName}, "")
	if code == 0 || !strings.Contains(stderr, "empty") {
		t.Errorf("empty note: exit = %d, stderr = %q; want failure naming an empty note", code, stderr)
	}
}

func TestMemoryCreateFailsWhenThePendingFolderCannotBeMade(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)

	// A regular file where the .tbhbdev folder belongs makes the store fail.
	err := os.WriteFile(filepath.Join(home, ".tbhbdev"), nil, 0o600)
	if err != nil {
		t.Fatalf("write file: %v", err)
	}

	code, stdout, stderr := runGuard(t, []string{memoryName, createName}, "note\n")
	if code == 0 || stdout != "" || !strings.Contains(stderr, "pending folder") {
		t.Errorf("exit = %d, stdout = %q, stderr = %q; want failure naming the pending folder", code, stdout, stderr)
	}
}
