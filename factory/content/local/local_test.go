// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package local_test

import (
	"crypto/sha256"
	"errors"
	"io/fs"
	"os"
	"sync"
	"syscall"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/contenttest"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/local"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

const (
	name    = "record.md"
	oldBody = "# Old\r\n"
	newBody = "# New\n\nA longer record.\n"
	mode    = 0o640
)

var _ error = syscall.Errno(0)

// Each test shares the process file size limit.
var fileSizeLimit sync.Mutex

func check(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatal(err)
	}
}

func seal(t *testing.T) (local.Store, write.Sealed) {
	t.Helper()

	fileSizeLimit.Lock()
	t.Cleanup(fileSizeLimit.Unlock)

	root, err := os.OpenRoot(t.TempDir())
	check(t, err)
	t.Cleanup(func() { check(t, root.Close()) })
	check(t, root.WriteFile(name, []byte(oldBody), mode))

	store := local.Store{Root: root}
	registry, err := kind.NewRegistry()
	check(t, err)

	var fake contenttest.Fake

	writer := write.Writer{
		Kinds: &registry, Transport: store, Schema: &fake, Linter: &fake, Scanner: &fake,
		Attribute: attribute.Ports{Identity: &fake, Trailers: &fake},
	}

	var target ref.Ref

	target.Kind, target.Path = "decision-record", name
	body := newBody
	expect := write.Expect{Version: nil, Digest: sha256.Sum256([]byte(oldBody))}
	patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}
	sealed, err := writer.Apply(t.Context(), target, patch, write.ApplyOptions{Expect: expect, LockHeld: false})
	check(t, err)

	return store, sealed
}

func checkFile(t *testing.T, store local.Store, want string) {
	t.Helper()

	got, err := store.Root.ReadFile(name)
	check(t, err)

	if string(got) != want {
		t.Errorf("ReadFile() = %q, want %q", got, want)
	}
}

func TestDigest(t *testing.T) {
	t.Parallel()

	store, sealed := seal(t)
	digest := sha256.Sum256([]byte(newBody))
	wrong := write.ApplyOptions{Expect: write.Expect{Version: nil, Digest: digest}, LockHeld: false}
	_, err := store.Write(t.Context(), sealed, wrong)

	if !errors.Is(err, write.ErrMoved) {
		t.Fatalf("Write() error = %v, want stale digest", err)
	}

	checkFile(t, store, oldBody)
}

func TestLock(t *testing.T) {
	t.Parallel()

	store, sealed := seal(t)
	lock, err := store.Root.OpenFile(".lock", os.O_CREATE|os.O_RDWR, 0o600)
	check(t, err)
	t.Cleanup(func() { check(t, lock.Close()) })
	descriptor, ctx := int(lock.Fd()), t.Context()
	check(t, syscall.Flock(descriptor, syscall.LOCK_EX))

	start := func(options write.ApplyOptions) <-chan error {
		done := make(chan error, 1)

		go func() {
			_, writeErr := store.Write(ctx, sealed, options)
			done <- writeErr
		}()

		return done
	}

	var options write.ApplyOptions

	waiting := start(options)
	select {
	case writeErr := <-waiting:
		t.Fatalf("Write() finished before the lock was released: %v", writeErr)
	case <-time.After(50 * time.Millisecond):
	}

	options.LockHeld = true

	select {
	case writeErr := <-start(options):
		check(t, writeErr)
	case <-time.After(3 * time.Second):
		t.Fatal("Write() waited for the caller's lock")
	}

	check(t, syscall.Flock(descriptor, syscall.LOCK_UN))

	err = <-waiting
	if !errors.Is(err, write.ErrMoved) {
		t.Fatalf("waiting Write() = %v, want stale snapshot", err)
	}

	checkFile(t, store, newBody)

	info, err := store.Root.Stat(name)
	if err != nil || info.Mode().Perm() != mode {
		t.Errorf("Stat() = %v, %v, want mode %o", info, err, mode)
	}
}

func TestFailedWrite(t *testing.T) {
	t.Parallel()

	store, sealed := seal(t)

	var limit syscall.Rlimit

	check(t, syscall.Getrlimit(syscall.RLIMIT_FSIZE, &limit))
	t.Cleanup(func() { check(t, syscall.Setrlimit(syscall.RLIMIT_FSIZE, &limit)) })

	small := syscall.Rlimit{Cur: uint64(len(oldBody)), Max: limit.Max}
	check(t, syscall.Setrlimit(syscall.RLIMIT_FSIZE, &small))

	var options write.ApplyOptions

	_, err := store.Write(t.Context(), sealed, options)
	if !errors.Is(err, syscall.EFBIG) {
		t.Fatalf("Write() error = %v, want file size limit", err)
	}

	checkFile(t, store, oldBody)

	files, err := fs.ReadDir(store.Root.FS(), ".")
	if err != nil || len(files) != 2 || files[0].Name() != ".lock" || files[1].Name() != name {
		t.Fatalf("store files = %v, %v", files, err)
	}
}
