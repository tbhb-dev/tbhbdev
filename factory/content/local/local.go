// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package local reads and writes content files under a store root. A write
// holds the store's lock, compares the file's sha256 digest with the caller's
// expected one, and replaces the file through a temporary file and a rename,
// so a failed write leaves the old file.
package local

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

const (
	lockName    = ".lock"
	defaultMode = 0o644
	lockMode    = 0o600
)

// ErrLocked reports that another writer holds the store's lock.
var ErrLocked = errors.New("local: the store is locked by another writer")

var _ error = syscall.Errno(0)

// Store is a directory of content files. Paths of a Ref are relative to Root
// and cannot leave it.
type Store struct {
	Root string
}

// Lock takes the store's lock without waiting and returns its release. A
// caller that holds it passes LockHeld to Write.
func Lock(root string) (func() error, error) {
	handle, err := os.OpenRoot(root)
	if err != nil {
		return nil, fmt.Errorf("local: %w", err)
	}

	file, err := handle.OpenFile(lockName, os.O_CREATE|os.O_RDWR, lockMode)

	err = errors.Join(err, handle.Close())
	if err != nil {
		return nil, fmt.Errorf("local: %w", err)
	}

	err = syscall.Flock(int(file.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
	if err != nil {
		if errors.Is(err, syscall.EWOULDBLOCK) {
			err = ErrLocked
		}

		return nil, errors.Join(fmt.Errorf("local: %w", err), file.Close())
	}

	return file.Close, nil
}

// Target reads the file at r.Path. Local files use the public rule set.
func (s Store) Target(_ context.Context, r ref.Ref) (write.Target, error) {
	raw, err := s.read(r.Path)
	if errors.Is(err, fs.ErrNotExist) {
		return write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: ref.Public, Exists: false}, nil
	} else if err != nil {
		return write.Target{}, fmt.Errorf("local: %w", err)
	}

	return write.Target{
		Current: doc.Parse(raw, doc.Markdown), Version: 0, Snapshot: sha256.Sum256(raw),
		Visibility: ref.Public, Exists: true,
	}, nil
}

// Write replaces the file at the sealed payload's path. Unless the caller
// holds the lock, it takes it first. The write refuses with content.stale
// when the live digest differs from a set Expect.Digest.
func (s Store) Write(_ context.Context, sealed write.Sealed, options write.ApplyOptions) (err error) {
	if !options.LockHeld {
		unlock, lockErr := Lock(s.Root)
		if lockErr != nil {
			return lockErr
		}

		defer func() { err = errors.Join(err, unlock()) }()
	}

	path := sealed.Ref().Path

	live, err := s.read(path)
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		return fmt.Errorf("local: %w", err)
	}

	if options.Expect.Digest != [32]byte{} && options.Expect.Digest != sha256.Sum256(live) {
		return &write.Error{Stage: write.StageWrite, Code: write.CodeStale, Findings: nil, Cause: write.ErrMoved}
	}

	return s.replace(path, sealed.Body())
}

// replace writes body to a temporary file beside path and renames it over
// path. The file keeps its old mode. A failure removes the temporary file.
func (s Store) replace(path string, body []byte) (err error) {
	handle, err := os.OpenRoot(s.Root)
	if err != nil {
		return fmt.Errorf("local: %w", err)
	}

	defer func() { err = errors.Join(err, handle.Close()) }()

	mode := fs.FileMode(defaultMode)

	info, statErr := handle.Stat(path)
	if statErr == nil {
		mode = info.Mode().Perm()
	}

	temp := path + ".tmp"

	file, err := handle.OpenFile(temp, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, mode)
	if err != nil {
		return fmt.Errorf("local: %w", err)
	}

	err = fill(file, body, mode)
	if err == nil {
		err = handle.Rename(temp, path)
	}

	if err != nil {
		return errors.Join(fmt.Errorf("local: %w", err), handle.Remove(temp))
	}

	return nil
}

// fill writes body, sets mode, syncs, and closes file.
func fill(file *os.File, body []byte, mode fs.FileMode) error {
	_, err := file.Write(body)
	if err == nil {
		err = file.Chmod(mode)
	}

	if err == nil {
		err = file.Sync()
	}

	return errors.Join(err, file.Close())
}

func (s Store) read(path string) ([]byte, error) {
	handle, err := os.OpenRoot(s.Root)
	if err != nil {
		return nil, fmt.Errorf("open root: %w", err)
	}

	raw, err := handle.ReadFile(path)
	closeErr := handle.Close()

	if err != nil {
		return nil, fmt.Errorf("read %s: %w", path, err)
	}

	if closeErr != nil {
		return nil, fmt.Errorf("close root: %w", closeErr)
	}

	return raw, nil
}
