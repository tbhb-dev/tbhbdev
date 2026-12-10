// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package local reads and replaces files in a content store.
package local

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

const (
	lockName                = ".lock"
	privateMode os.FileMode = 0o600
)

// Store uses a caller-owned root and serializes writes through its .lock file.
type Store struct{ Root *os.Root }

var _ error = syscall.Errno(0)

// Target reads the raw snapshot and Markdown document. Local content uses
// the public visibility rules.
func (s Store) Target(_ context.Context, r ref.Ref) (write.Target, error) {
	name := filepath.Clean(r.Path)
	if !filepath.IsLocal(r.Path) || name == lockName {
		return write.Target{}, fmt.Errorf("local target %q: %w", r.Path, os.ErrInvalid)
	}

	raw, err := s.Root.ReadFile(name)
	if errors.Is(err, os.ErrNotExist) {
		return write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: ref.Public, Exists: false}, nil
	}

	if err != nil {
		return write.Target{}, fmt.Errorf("read target: %w", err)
	}

	return write.Target{
		Current: doc.Parse(
			raw,
			doc.Markdown,
		),
		Version:    0,
		Snapshot:   sha256.Sum256(raw),
		Visibility: ref.Public,
		Exists:     true,
	}, nil
}

// Write checks the snapshot under the store lock and atomically replaces the
// target. LockHeld lets a caller keep that lock across multiple writes.
func (s Store) Write(ctx context.Context, sealed write.Sealed, options write.ApplyOptions) (write.Result, error) {
	if options.LockHeld {
		return s.writeLocked(ctx, sealed, options.Expect)
	}

	lock, err := s.Root.OpenFile(lockName, os.O_CREATE|os.O_RDWR, privateMode)
	if err != nil {
		return write.Result{}, fmt.Errorf("open store lock: %w", err)
	}

	for {
		err = syscall.Flock(int(lock.Fd()), syscall.LOCK_EX)
		if !errors.Is(err, syscall.EINTR) {
			break
		}
	}

	if err != nil {
		return write.Result{}, fmt.Errorf("lock store: %w", errors.Join(err, lock.Close()))
	}

	result, err := s.writeLocked(ctx, sealed, options.Expect)

	return result, errors.Join(err, lock.Close())
}

func (s Store) writeLocked(ctx context.Context, sealed write.Sealed, expect write.Expect) (write.Result, error) {
	live, err := s.Target(ctx, sealed.Ref())
	if err != nil {
		return write.Result{}, err
	}

	err = sealed.CheckSnapshot(live, expect)
	if err != nil {
		return write.Result{}, fmt.Errorf("write local target: %w", err)
	}

	name := filepath.Clean(sealed.Ref().Path)
	mode := privateMode

	if live.Exists {
		info, statErr := s.Root.Stat(name)
		if statErr != nil {
			return write.Result{}, fmt.Errorf("read target mode: %w", statErr)
		}

		mode = info.Mode().Perm()
	}

	temporary := filepath.Join(filepath.Dir(name), ".content-"+rand.Text())

	file, err := s.Root.OpenFile(temporary, os.O_WRONLY|os.O_CREATE|os.O_EXCL, privateMode)
	if err != nil {
		return write.Result{}, fmt.Errorf("stage target: %w", err)
	}

	_, writeErr := file.Write(sealed.Body())

	err = errors.Join(writeErr, file.Chmod(mode), file.Sync(), file.Close())
	if err == nil {
		err = s.Root.Rename(temporary, name)
	}

	if err != nil {
		return write.Result{}, fmt.Errorf("replace target: %w", errors.Join(err, s.Root.Remove(temporary)))
	}

	return write.Result{Ref: sealed.Ref()}, nil
}
