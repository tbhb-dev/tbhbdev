// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/memory"
	domain "go.tbhb.dev/tbhbdev/factory/cli/internal/domain/memory"
)

func names(t *testing.T, dir string) []string {
	t.Helper()

	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("read store: %v", err)
	}

	var found []string

	for _, entry := range entries {
		found = append(found, entry.Name())
	}

	return found
}

func TestCreateRecordsOnePendingNote(t *testing.T) {
	t.Parallel()

	dir := filepath.Join(t.TempDir(), "pending")

	var out bytes.Buffer

	err := memory.Run([]string{"create"}, strings.NewReader("  Prefer small PRs.\n"), &out, dir)
	if err != nil {
		t.Fatalf("Run() = %v, want nil", err)
	}

	id := strings.TrimSpace(out.String())
	if got := names(t, dir); len(got) != 1 || got[0] != id+".json" {
		t.Fatalf("store = %v, want only %s.json", got, id)
	}

	data, err := os.ReadFile(filepath.Join(dir, id+".json"))
	if err != nil {
		t.Fatalf("read record: %v", err)
	}

	var record domain.Pending

	err = json.Unmarshal(data, &record)
	if err != nil {
		t.Fatalf("decode record: %v", err)
	}

	if record.Action != domain.Create || record.Body != "Prefer small PRs." || !strings.HasPrefix(record.Path, "shared/") {
		t.Errorf("record = %+v, want a shared create of the trimmed note", record)
	}

	if record.ID() != id {
		t.Errorf("record ID = %s, want printed ID %s", record.ID(), id)
	}
}

func TestCreateRefusesEmptyInputAndLeavesNoRecord(t *testing.T) {
	t.Parallel()

	dir := filepath.Join(t.TempDir(), "pending")

	err := memory.Run([]string{"create"}, strings.NewReader(" \n\t"), &bytes.Buffer{}, dir)
	if !errors.Is(err, domain.ErrEmpty) {
		t.Fatalf("Run() = %v, want ErrEmpty", err)
	}

	if _, statErr := os.Stat(dir); !errors.Is(statErr, os.ErrNotExist) {
		t.Errorf("store folder exists after an empty note: %v", statErr)
	}
}

func TestCreateFailedWriteLeavesStoreUnchanged(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()

	record, err := domain.NewCreate("blocked note")
	if err != nil {
		t.Fatalf("NewCreate() = %v", err)
	}

	// A folder where the record file belongs makes the final rename fail.
	blocker := filepath.Join(dir, record.ID()+".json")

	err = os.Mkdir(blocker, 0o750)
	if err != nil {
		t.Fatalf("make blocker: %v", err)
	}

	err = memory.Run([]string{"create"}, strings.NewReader("blocked note"), &bytes.Buffer{}, dir)
	if err == nil {
		t.Fatal("Run() = nil, want a write failure")
	}

	if got := names(t, dir); len(got) != 1 || got[0] != record.ID()+".json" {
		t.Errorf("store = %v, want only the blocker and no temporary file", got)
	}

	// A store folder that cannot be created is a failure too.
	file := filepath.Join(dir, "file")

	err = os.WriteFile(file, nil, 0o600)
	if err != nil {
		t.Fatalf("write file: %v", err)
	}

	err = memory.Run([]string{"create"}, strings.NewReader("note"), &bytes.Buffer{}, filepath.Join(file, "pending"))
	if err == nil {
		t.Error("Run() = nil, want a failure under a regular file")
	}
}

func TestRunRejectsBadArguments(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{nil, {"edit"}, {"create", "extra"}} {
		err := memory.Run(args, strings.NewReader("note"), &bytes.Buffer{}, t.TempDir())
		if !errors.Is(err, memory.ErrUsage) {
			t.Errorf("args %v: err = %v, want ErrUsage", args, err)
		}
	}
}
