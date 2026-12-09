// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package files writes files atomically, locks them against concurrent
// writers, and digests their content.
package files

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"syscall"
)

var _ error = syscall.Errno(0)

// Digest returns the lowercase hex SHA-256 of data.
func Digest(data []byte) string {
	sum := sha256.Sum256(data)

	return hex.EncodeToString(sum[:])
}

// WriteAtomic replaces the file at path with data. A reader sees the old
// content or the new content, never a mix, and a failed write leaves the old
// file in place with no temporary file behind.
func WriteAtomic(path string, data []byte, perm os.FileMode) error {
	return writeAtomic(path, data, perm, nil)
}

// writeAtomic runs the steps of WriteAtomic. When step is not nil it is called
// before each named step and a non-nil result stops the write there.
func writeAtomic(path string, data []byte, perm os.FileMode, step func(name string) error) error {
	dir := filepath.Dir(path)

	err := runHook(step, "create")
	if err != nil {
		return err
	}

	tmp, err := os.CreateTemp(dir, "."+filepath.Base(path)+".tmp-*")
	if err != nil {
		return fmt.Errorf("create temp file for %s: %w", path, err)
	}

	err = replace(tmp, path, data, perm, step)
	if err != nil {
		_ = tmp.Close()           //nolint:errcheck // best-effort cleanup; the write error is returned
		_ = os.Remove(tmp.Name()) //nolint:errcheck,gosec // best-effort cleanup; the write error is returned

		return err
	}

	return syncDir(dir)
}

func runHook(step func(name string) error, name string) error {
	if step == nil {
		return nil
	}

	return step(name)
}

// replace fills tmp and renames it over path.
func replace(tmp *os.File, path string, data []byte, perm os.FileMode, step func(name string) error) error {
	actions := []struct {
		run  func() error
		name string
	}{
		{name: "write", run: func() error {
			_, err := tmp.Write(data)
			if err != nil {
				return fmt.Errorf("write: %w", err)
			}

			return nil
		}},
		{name: "chmod", run: func() error { return tmp.Chmod(perm) }},
		{name: "sync", run: tmp.Sync},
		{name: "close", run: tmp.Close},
		{name: "rename", run: func() error {
			return os.Rename(tmp.Name(), path) //nolint:gosec // the caller names the path
		}},
	}

	for _, action := range actions {
		err := runHook(step, action.name)
		if err != nil {
			return err
		}

		err = action.run()
		if err != nil {
			return fmt.Errorf("%s %s: %w", action.name, path, err)
		}
	}

	return nil
}

// syncDir makes a rename in dir durable.
func syncDir(dir string) error {
	handle, err := os.Open(dir) //nolint:gosec // the caller names the directory
	if err != nil {
		return fmt.Errorf("open directory %s: %w", dir, err)
	}

	err = errors.Join(handle.Sync(), handle.Close())
	if err != nil {
		return fmt.Errorf("sync directory %s: %w", dir, err)
	}

	return nil
}

// Lock is an exclusive advisory lock on a lock file.
type Lock struct {
	file *os.File
}

// Acquire blocks until it holds the exclusive lock on path, creating the lock
// file if needed. The lock excludes every other holder, in this process or
// another, until Release. Lock a file next to the data, not the data file
// itself, because WriteAtomic replaces the data file.
func Acquire(path string) (*Lock, error) {
	handle, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0o600) //nolint:gosec // the caller names its lock file
	if err != nil {
		return nil, fmt.Errorf("open lock file %s: %w", path, err)
	}

	for {
		err = syscall.Flock(int(handle.Fd()), syscall.LOCK_EX)
		if !errors.Is(err, syscall.EINTR) {
			break
		}
	}

	if err != nil {
		err = errors.Join(err, handle.Close())

		return nil, fmt.Errorf("lock %s: %w", path, err)
	}

	return &Lock{file: handle}, nil
}

// Release drops the lock. Closing the file releases the flock.
func (l *Lock) Release() error {
	err := l.file.Close()
	if err != nil {
		return fmt.Errorf("release lock %s: %w", l.file.Name(), err)
	}

	return nil
}
