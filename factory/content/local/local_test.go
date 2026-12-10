// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package local_test

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/contenttest"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/local"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

const (
	oldText = "# Old\n\nold\n"
	newText = "# New\n\nnew\n"
	fileOld = 0o600
)

func digest(text string) [32]byte { return sha256.Sum256([]byte(text)) }

func reference(path string) ref.Ref {
	return ref.Ref{Kind: ref.File, Repo: ref.Repo{Owner: "o", Name: "r"}, ID: "", Commit: "", Path: path, Number: 0}
}

// newStore makes a store holding one file with the old text, mode 600.
func newStore(t *testing.T, path string) local.Store {
	t.Helper()

	root := t.TempDir()

	err := os.WriteFile(filepath.Join(root, path), []byte(oldText), fileOld)
	if err != nil {
		t.Fatalf("WriteFile() error = %v", err)
	}

	return local.Store{Root: root}
}

// send writes the new text over the old file.
func send(t *testing.T, store local.Store, path string, expect [32]byte, held bool) error {
	t.Helper()

	world := &contenttest.World{
		Refuse: "",
		Calls:  nil,
		Existing: write.Target{
			Current: doc.Parse([]byte(oldText), doc.Markdown), Version: 0, Snapshot: digest(oldText),
			Visibility: ref.Public, Exists: true,
		},
	}
	sealed := world.Seal(t, reference(path), newText)
	options := write.ApplyOptions{Expect: write.Expect{Version: nil, Digest: expect}, LockHeld: held}

	err := store.Write(t.Context(), sealed, options)
	if err != nil {
		return fmt.Errorf("send: %w", err)
	}

	return nil
}

// live returns the digest of the file as the store reads it.
func live(t *testing.T, store local.Store, path string) [32]byte {
	t.Helper()

	got, err := store.Target(t.Context(), reference(path))
	if err != nil {
		t.Fatalf("Target() error = %v", err)
	}

	return got.Snapshot
}

func perm(t *testing.T, path string) os.FileMode {
	t.Helper()

	info, err := os.Stat(path)
	if err != nil || info == nil {
		t.Errorf("Stat() = %v, %v", info, err)

		return 0
	}

	return info.Mode().Perm()
}

func TestTargetReadsTheFileAndItsDigest(t *testing.T) {
	t.Parallel()

	store := newStore(t, "a.md")

	got, err := store.Target(t.Context(), reference("a.md"))
	if err != nil || !got.Exists || got.Snapshot != digest(oldText) || got.Visibility != ref.Public {
		t.Fatalf("Target() = %+v, %v; want the live file with its sha256 and public rules", got, err)
	}
}

func TestWriteReplacesTheFileAndKeepsItsMode(t *testing.T) {
	t.Parallel()

	store := newStore(t, "a.md")

	err := send(t, store, "a.md", digest(oldText), false)
	if err != nil {
		t.Fatalf("Write() error = %v", err)
	}

	mode := perm(t, filepath.Join(store.Root, "a.md"))
	if live(t, store, "a.md") != digest(newText) || mode != fileOld {
		t.Errorf("file mode %v, want the new text with mode 600", mode)
	}
}

func TestWriteRefusesADigestMismatch(t *testing.T) {
	t.Parallel()

	store := newStore(t, "a.md")

	err := send(t, store, "a.md", [32]byte{1}, false)

	var refusal *write.Error
	if !errors.As(err, &refusal) || refusal.Code != write.CodeStale || !errors.Is(err, write.ErrMoved) {
		t.Fatalf("Write() error = %v, want a content.stale refusal", err)
	}

	if live(t, store, "a.md") != digest(oldText) {
		t.Error("file changed after a refused write")
	}
}

func TestWriteTakesTheLockUnlessTheCallerHoldsIt(t *testing.T) {
	t.Parallel()

	store := newStore(t, "a.md")

	unlock, err := local.Lock(store.Root)
	if err != nil {
		t.Fatalf("Lock() error = %v", err)
	}

	t.Cleanup(func() {
		unlockErr := unlock()
		if unlockErr != nil {
			t.Errorf("unlock error = %v", unlockErr)
		}
	})

	err = send(t, store, "a.md", [32]byte{}, false)
	if !errors.Is(err, local.ErrLocked) {
		t.Fatalf("Write() without LockHeld error = %v, want ErrLocked", err)
	}

	if live(t, store, "a.md") != digest(oldText) {
		t.Fatal("file changed while another writer held the lock")
	}

	err = send(t, store, "a.md", [32]byte{}, true)
	if err != nil || live(t, store, "a.md") != digest(newText) {
		t.Errorf("Write() with LockHeld error = %v, want the new text written", err)
	}
}

func TestFailedWriteLeavesTheOldFileAndNoTemporaryFile(t *testing.T) {
	t.Parallel()

	// The temporary file name is the file name plus a suffix, so a name at the
	// length limit makes the temporary file impossible to create.
	long := strings.Repeat("n", 252)
	store := newStore(t, long)

	err := send(t, store, long, [32]byte{}, false)
	if err == nil {
		t.Fatal("Write() error = nil, want a failure")
	}

	if live(t, store, long) != digest(oldText) {
		t.Error("file changed after a failed write")
	}

	entries, err := os.ReadDir(store.Root)
	if err != nil {
		t.Fatalf("ReadDir() error = %v", err)
	}

	for _, entry := range entries {
		if entry.Name() != long && entry.Name() != ".lock" {
			t.Errorf("stray file %q left behind", entry.Name())
		}
	}
}
