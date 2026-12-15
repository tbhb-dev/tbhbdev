// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package pendingstore_test

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/pendingstore"
)

func TestDirIsInsideTheHome(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)

	dir, err := pendingstore.Dir()
	if err != nil || dir != filepath.Join(home, ".tbhbdev", "memory", "pending") {
		t.Errorf("Dir() = %q, %v; want the pending folder in the home", dir, err)
	}
}

func TestStoreWritesOneFilePerRecord(t *testing.T) {
	t.Parallel()

	dir := filepath.Join(t.TempDir(), "pending")

	err := pendingstore.Store(dir)("abc", []byte(`{"id":"abc"}`))
	if err != nil {
		t.Fatalf("Store: %v", err)
	}

	got, err := os.ReadFile(filepath.Clean(filepath.Join(dir, "abc.json")))
	if err != nil || string(got) != `{"id":"abc"}` {
		t.Errorf("record = %q, %v; want the stored data", got, err)
	}

	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) != 1 {
		t.Errorf("folder = %v, %v; want only the record", entries, err)
	}
}

func TestStoreFailsWhenTheFolderCannotBeMade(t *testing.T) {
	t.Parallel()

	blocker := filepath.Join(t.TempDir(), "file")

	err := os.WriteFile(blocker, nil, 0o600)
	if err != nil {
		t.Fatalf("write file: %v", err)
	}

	err = pendingstore.Store(filepath.Join(blocker, "pending"))("abc", []byte("x"))
	if err == nil || !strings.Contains(err.Error(), "pending folder") {
		t.Errorf("Store error = %v; want failure naming the pending folder", err)
	}
}

func TestStoreRemovesTempFileWhenRenameFails(t *testing.T) {
	t.Parallel()

	dir := filepath.Join(t.TempDir(), "pending")
	store := pendingstore.Store(dir)

	err := store("keep", []byte(`{"id":"keep"}`))
	if err != nil {
		t.Fatalf("seed Store: %v", err)
	}

	err = os.Mkdir(filepath.Join(dir, "blocked.json"), 0o750)
	if err != nil {
		t.Fatalf("mkdir blocker: %v", err)
	}

	err = store("blocked", []byte(`{"id":"blocked"}`))
	if err == nil || !strings.Contains(err.Error(), "publish record") {
		t.Fatalf("Store error = %v; want failure naming publish record", err)
	}

	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("readdir: %v", err)
	}

	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		names = append(names, entry.Name())
	}

	if !slices.Equal(names, []string{"blocked.json", "keep.json"}) {
		t.Errorf("folder = %v, want only blocked.json and keep.json", names)
	}

	got, err := os.ReadFile(filepath.Clean(filepath.Join(dir, "keep.json")))
	if err != nil || string(got) != `{"id":"keep"}` {
		t.Errorf("keep.json = %q, %v; want the earlier record", got, err)
	}
}
