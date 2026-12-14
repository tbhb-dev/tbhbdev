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

func TestReportReadsFiles(t *testing.T) {
	t.Parallel()

	directory := t.TempDir()
	extractPath := filepath.Join(directory, "extract.json")
	eventsPath := filepath.Join(directory, "events.jsonl")

	for path, body := range map[string]string{
		extractPath: `{"version":1,"asOf":"2026-01-15T00:00:00Z"}`,
		eventsPath: `{"eventId":"event","engine":"workflow","mergedAt":"2026-01-14T08:00:00Z",` +
			`"mergeKey":{"repository":"example/widgets","number":7,"headSha":"head"}}`,
	} {
		err := os.WriteFile(path, []byte(body), 0o600)
		if err != nil {
			t.Fatal(err)
		}
	}

	args := []string{reportCommand, extractPath, eventsPath}

	code, stdout, stderr := runCommand(t, args, "")
	if code != 0 || stderr != "" || !strings.Contains(stdout, `"readOnly":true`) ||
		!strings.Contains(stdout, `"workflowOnly":[{"repository":"example/widgets"`) {
		t.Fatalf("report exit = %d, stdout = %q, stderr = %q", code, stdout, stderr)
	}

	replayCode, replay, replayErr := runCommand(t, args, "")
	if replayCode != 0 || replayErr != "" || replay != stdout {
		t.Fatalf("replay exit = %d, stdout = %q, stderr = %q", replayCode, replay, replayErr)
	}

	code, stdout, stderr = runCommand(t, []string{reportCommand, extractPath, eventsPath + ".missing"}, "")
	if code == 0 || stdout != "" || !strings.Contains(stderr, "read events") {
		t.Errorf("missing events exit = %d, stdout = %q, stderr = %q", code, stdout, stderr)
	}
}

const (
	guardCommand  = "guard"
	memoryName    = "memory"
	createName    = "create"
	reportCommand = "report"
)

func runCommand(t *testing.T, args []string, stdin string) (int, string, string) {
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

			code, stdout, stderr := runCommand(t, args, `{"tool_name":"add_ad_hoc_note"}`)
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
		code, _, stderr := runCommand(t, args, "{}")
		if code == 0 || !strings.Contains(stderr, "usage") {
			t.Errorf("args %v: exit = %d, stderr = %q; want failure with usage", args, code, stderr)
		}
	}
}

func TestMemoryCreateRecordsTheNoteTheGuardNames(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)

	dir := filepath.Join(home, ".tbhbdev", "memory", "pending")

	code, stdout, stderr := runCommand(t, []string{memoryName, createName}, "Keep PRs small.\n")
	if code != 0 || stderr != "" {
		t.Fatalf("exit = %d, stderr = %q; want 0 and empty stderr", code, stderr)
	}

	files, err := os.ReadDir(dir)
	if err != nil || len(files) != 1 || files[0].Name() != strings.TrimSpace(stdout)+".json" {
		t.Fatalf("store = %v (%v), want one record named after the printed ID %q", files, err, stdout)
	}

	code, _, stderr = runCommand(t, []string{memoryName, createName}, "")
	if code == 0 || !strings.Contains(stderr, "empty") {
		t.Errorf("empty note: exit = %d, stderr = %q; want failure naming an empty note", code, stderr)
	}

	files, err = os.ReadDir(dir)
	if err != nil || len(files) != 1 {
		t.Errorf("store after an empty note = %v (%v), want the one earlier record", files, err)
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

	code, stdout, stderr := runCommand(t, []string{memoryName, createName}, "note\n")
	if code == 0 || stdout != "" || !strings.Contains(stderr, "pending folder") {
		t.Errorf("exit = %d, stdout = %q, stderr = %q; want failure naming the pending folder", code, stdout, stderr)
	}

	entries, err := os.ReadDir(home)
	if err != nil || len(entries) != 1 || entries[0].IsDir() {
		t.Errorf("home after a failed write = %v (%v), want only the blocking file", entries, err)
	}
}
