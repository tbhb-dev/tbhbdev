// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package local_test

import (
	"crypto/sha256"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"syscall"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/contenttest"
	"go.tbhb.dev/tbhbdev/factory/content/local"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

const (
	oldBody = "# Old\n\nold text\n"
	newBody = "# New\n\nnew text\n"
	name    = "note.md"
)

// store makes a store root that holds note.md with oldBody.
func store(t *testing.T) (local.Transport, string) {
	t.Helper()

	root := t.TempDir()
	path := filepath.Join(root, name)

	err := os.WriteFile(path, []byte(oldBody), 0o400)
	if err != nil {
		t.Fatal(err)
	}

	return local.Transport{Root: root}, path
}

// options builds the options of a write.
func options(digest [32]byte, lockHeld bool) write.ApplyOptions {
	return write.ApplyOptions{Expect: write.Expect{Version: nil, Digest: digest}, LockHeld: lockHeld}
}

// code returns the code of a write.Error, or the empty string for any other error.
func code(err error) string {
	if refusal, ok := errors.AsType[*write.Error](err); ok {
		return refusal.Code
	}

	return ""
}

// mustFail writes sealed and fails the test when the write succeeds.
func mustFail(t *testing.T, transport local.Transport, sealed write.Sealed) {
	t.Helper()

	err := transport.Write(t.Context(), sealed, options([32]byte{}, true))
	if err == nil {
		t.Fatal("Write() = nil, want an error")
	}
}

func read(t *testing.T, path string) string {
	t.Helper()

	raw, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		t.Fatal(err)
	}

	return string(raw)
}

func mode(t *testing.T, path string) fs.FileMode {
	t.Helper()

	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)

		return 0
	}

	return info.Mode().Perm()
}

// count returns the number of entries in the store root.
func count(t *testing.T, root string) int {
	t.Helper()

	matches, err := filepath.Glob(filepath.Join(root, "*"))
	if err != nil {
		t.Fatal(err)
	}

	// The lock file stays after a write, so it is not an entry.
	entries := 0

	for _, match := range matches {
		if filepath.Base(match) != local.LockName {
			entries++
		}
	}

	return entries
}

func TestWriteReplacesTheFileAndKeepsItsMode(t *testing.T) {
	t.Parallel()

	transport, path := store(t)
	sealed := contenttest.Seal(t, transport, name, newBody)

	err := transport.Write(t.Context(), sealed, options(sha256.Sum256([]byte(oldBody)), false))
	if err != nil {
		t.Fatalf("Write() = %v", err)
	}

	if got := read(t, path); got != newBody {
		t.Errorf("file = %q", got)
	}

	if got := mode(t, path); got != 0o400 {
		t.Errorf("mode = %v, want the old mode", got)
	}

	if entries := count(t, transport.Root); entries != 1 {
		t.Errorf("%d entries, want the lock released and no temporary file", entries)
	}
}

func TestWriteRefusesADigestMismatch(t *testing.T) {
	t.Parallel()

	transport, path := store(t)
	sealed := contenttest.Seal(t, transport, name, newBody)

	for _, digest := range [][32]byte{{1}, sha256.Sum256([]byte("another body"))} {
		err := transport.Write(t.Context(), sealed, options(digest, false))
		if got := code(err); got != write.CodeStale {
			t.Fatalf("Write() = %v, want a content.stale refusal, got code %q", err, got)
		}
	}

	if got := read(t, path); got != oldBody || count(t, transport.Root) != 1 {
		t.Errorf("file = %q, %d entries, want the old file alone", got, count(t, transport.Root))
	}
}

func TestWriteRefusesAHeldLockUnlessTheCallerHoldsIt(t *testing.T) {
	t.Parallel()

	transport, path := store(t)
	sealed := contenttest.Seal(t, transport, name, newBody)
	lock := filepath.Join(transport.Root, local.LockName)

	holder, err := os.OpenFile(lock, os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(func() { _ = holder.Close() })

	err = syscall.Flock(int(holder.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
	if err != nil {
		t.Fatal(err)
	}

	err = transport.Write(t.Context(), sealed, options([32]byte{}, false))
	if !errors.Is(err, local.ErrLocked) || read(t, path) != oldBody {
		t.Fatalf("Write() = %v, file = %q, want ErrLocked and the old file", err, read(t, path))
	}

	err = transport.Write(t.Context(), sealed, options([32]byte{}, true))
	if err != nil || read(t, path) != newBody {
		t.Fatalf("Write() with LockHeld = %v, file = %q", err, read(t, path))
	}

	_, statErr := os.Stat(lock)
	if statErr != nil {
		t.Errorf("a caller's lock was released: %v", statErr)
	}
}

func TestWriteReusesAnUnlockedLockFileAndLeavesIt(t *testing.T) {
	t.Parallel()

	transport, path := store(t)
	sealed := contenttest.Seal(t, transport, name, newBody)
	lock := filepath.Join(transport.Root, local.LockName)

	err := os.WriteFile(lock, nil, 0o600)
	if err != nil {
		t.Fatal(err)
	}

	err = transport.Write(t.Context(), sealed, options([32]byte{}, false))
	if err != nil || read(t, path) != newBody {
		t.Fatalf("Write() = %v, file = %q, want the new file", err, read(t, path))
	}

	_, statErr := os.Stat(lock)
	if statErr != nil {
		t.Errorf("the lock file was removed: %v", statErr)
	}
}

func TestFailedWriteLeavesTheOldContentAndNoTemporaryFile(t *testing.T) {
	t.Parallel()

	transport, _ := store(t)
	sealed := contenttest.Seal(t, transport, "dir", newBody)
	dir := filepath.Join(transport.Root, "dir")

	err := os.MkdirAll(filepath.Join(dir, "inner"), 0o700)
	if err != nil {
		t.Fatal(err)
	}

	// A rename cannot replace a directory that holds entries.
	mustFail(t, transport, sealed)

	if entries := count(t, transport.Root); entries != 2 {
		t.Errorf("%d entries, want note.md and dir only", entries)
	}
}

func TestTargetReadsTheFileAndRefusesAPathOutsideTheRoot(t *testing.T) {
	t.Parallel()

	transport, _ := store(t)
	sealed := contenttest.Seal(t, transport, name, newBody)

	live, err := transport.Target(t.Context(), sealed.Ref())
	if err != nil || !live.Exists || live.Snapshot != sha256.Sum256([]byte(oldBody)) {
		t.Fatalf("Target() = %+v, %v", live, err)
	}

	outside := sealed.Ref()
	outside.Path = "../escape.md"

	_, err = transport.Target(t.Context(), outside)
	if !errors.Is(err, local.ErrPath) || code(err) != write.CodeInvalid {
		t.Errorf("Target() = %v, want ErrPath with code %q", err, write.CodeInvalid)
	}
}
