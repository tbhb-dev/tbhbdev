// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package files writes files atomically, locks them against concurrent
// writers, and digests their content.
//
// # Production callers
//
// factory/agent-capacity/internal/cli, factory/agent-capacity/internal/spool,
// factory/host-health/internal/hosthealth, factory/mcp/internal/escalations.
//
// # Test callers
//
// factory/support/files.
//
// # Planned consumers
//
// The Go issue store, run records, and installer are planned users of atomic
// writes and locks.
package files

import (
	"crypto/rand"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/support/files/digest"
)

// privateMode is the mode of the temporary file and of the lock file.
const privateMode os.FileMode = 0o600

var _ error = syscall.Errno(0)

// Digest returns the lowercase hex SHA-256 of data.
func Digest(data []byte) string {
	return digest.SHA256(data)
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
	root, err := os.OpenRoot(filepath.Dir(path))
	if err != nil {
		return fmt.Errorf("open directory of %s: %w", path, err)
	}

	err = writeIn(root, filepath.Base(path), data, perm, step)

	return errors.Join(err, root.Close())
}

// writeIn writes the file name in root through a temporary file.
func writeIn(root *os.Root, name string, data []byte, perm os.FileMode, step func(name string) error) error {
	err := runHook(step, "create")
	if err != nil {
		return err
	}

	// Keep the temporary name short even when the destination uses the full filename limit.
	tmpName := ".tmp-" + rand.Text()
	if len(tmpName) == len(name) {
		tmpName += "."
	}

	tmp, err := root.OpenFile(tmpName, os.O_WRONLY|os.O_CREATE|os.O_EXCL, privateMode)
	if err != nil {
		return fmt.Errorf("create temp file for %s: %w", name, err)
	}

	actions := []struct {
		run  func() error
		name string
	}{
		{name: "write", run: func() error {
			_, writeErr := tmp.Write(data)
			if writeErr != nil {
				return fmt.Errorf("write data: %w", writeErr)
			}

			return nil
		}},
		{name: "chmod", run: func() error { return tmp.Chmod(perm) }},
		{name: "sync", run: tmp.Sync},
		{name: "close", run: tmp.Close},
		{name: "rename", run: func() error { return root.Rename(tmpName, name) }},
	}

	for _, action := range actions {
		err = runHook(step, action.name)
		if err == nil {
			err = action.run()
		}

		if err != nil {
			closeErr := tmp.Close()
			if errors.Is(closeErr, os.ErrClosed) {
				closeErr = nil
			}

			return errors.Join(fmt.Errorf("%s %s: %w", action.name, name, err), closeErr, root.Remove(tmpName))
		}
	}

	return syncDir(root)
}

func runHook(step func(name string) error, name string) error {
	if step == nil {
		return nil
	}

	return step(name)
}

// syncDir makes a rename in root durable.
func syncDir(root *os.Root) error {
	handle, err := root.Open(".")
	if err != nil {
		return fmt.Errorf("open directory %s: %w", root.Name(), err)
	}

	err = errors.Join(handle.Sync(), handle.Close())
	if err != nil {
		return fmt.Errorf("sync directory %s: %w", root.Name(), err)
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
	handle, err := openLockFile(path)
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

// openLockFile opens, and creates if needed, the file at path.
func openLockFile(path string) (*os.File, error) {
	root, err := os.OpenRoot(filepath.Dir(path))
	if err != nil {
		return nil, fmt.Errorf("open directory: %w", err)
	}

	handle, err := root.OpenFile(filepath.Base(path), os.O_CREATE|os.O_RDWR, privateMode)

	return handle, errors.Join(err, root.Close())
}

// Release drops the lock. Closing the file releases the flock.
func (l *Lock) Release() error {
	err := l.file.Close()
	if err != nil {
		return fmt.Errorf("release lock %s: %w", l.file.Name(), err)
	}

	return nil
}
