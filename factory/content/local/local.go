// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package local reads and writes content files under a store root. A write
// holds the store's lock, compares the sha256 digest of the file's raw bytes
// with the caller's expected digest, and replaces the file through a
// temporary file and a rename. A failed write leaves the old file in place
// and no temporary file behind.
package local

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// LockName is the lock file in the store root.
const LockName = ".lock"

const newFileMode fs.FileMode = 0o644

// ErrLocked is the cause of a refusal because another writer holds the lock.
var ErrLocked = errors.New("local: the store is locked by another writer")

// ErrPath is the cause of a refusal because a path leaves the store root.
var ErrPath = errors.New("local: the path is not inside the store root")

// The lock's refusal wraps the system error for a held lock.
var _ error = syscall.Errno(0)

// Transport reads and writes files under Root.
type Transport struct {
	Root string
}

// Target reads the file at reference.Path. A missing file is a target that does not
// exist. Local content is checked with the public rules.
func (t Transport) Target(_ context.Context, reference ref.Ref) (write.Target, error) {
	path, err := t.path(reference)
	if err != nil {
		return write.Target{}, err
	}

	raw, err := os.ReadFile(filepath.Clean(path))
	if errors.Is(err, fs.ErrNotExist) {
		return write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: ref.Public, Exists: false}, nil
	} else if err != nil {
		return write.Target{}, fmt.Errorf("local: read %s: %w", reference.Path, err)
	}

	return write.Target{
		Current:    doc.Parse(raw, doc.Markdown),
		Snapshot:   sha256.Sum256(raw),
		Version:    0,
		Visibility: ref.Public,
		Exists:     true,
	}, nil
}

// Write replaces the file with the sealed body. Unless the options say the
// caller holds the lock, it takes the lock first. A nonzero Expect.Digest
// must equal the digest of the file's bytes now, or the write refuses as stale.
func (t Transport) Write(_ context.Context, sealed write.Sealed, options write.ApplyOptions) (err error) {
	path, err := t.path(sealed.Ref())
	if err != nil {
		return err
	}

	if !options.LockHeld {
		release, lockErr := lock(filepath.Join(t.Root, LockName))
		if lockErr != nil {
			return lockErr
		}

		defer func() { err = errors.Join(err, release()) }()
	}

	mode, err := checkOld(path, options.Expect.Digest)
	if err != nil {
		return err
	}

	return replace(path, sealed.Body(), mode)
}

// lock takes a non-blocking exclusive advisory lock on the lock file, creating
// the file if it is missing. Another writer's lock file may stay in place
// after it releases, so only a held lock refuses. The returned function
// releases the lock and leaves the file.
func lock(path string) (func() error, error) {
	file, err := os.OpenFile(filepath.Clean(path), os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return nil, fmt.Errorf("local: open the lock: %w", err)
	}

	err = syscall.Flock(int(file.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
	if err != nil {
		closeErr := file.Close()
		if errors.Is(err, syscall.EWOULDBLOCK) {
			err = &write.Error{
				Stage:    write.StageWrite,
				Code:     write.CodeTool,
				Cause:    fmt.Errorf("%w: %w", ErrLocked, err),
				Findings: nil,
			}
		} else {
			err = fmt.Errorf("local: lock %s: %w", path, err)
		}

		return nil, errors.Join(err, closeErr)
	}

	return func() error {
		closeErr := file.Close()
		if closeErr != nil {
			return fmt.Errorf("local: release the lock: %w", closeErr)
		}

		return nil
	}, nil
}

// path returns the file for reference, refusing a path that leaves the root.
func (t Transport) path(reference ref.Ref) (string, error) {
	if !filepath.IsLocal(reference.Path) {
		return "", &write.Error{
			Stage:    write.StagePrepare,
			Code:     write.CodeInvalid,
			Cause:    fmt.Errorf("%w: %q", ErrPath, reference.Path),
			Findings: nil,
		}
	}

	return filepath.Join(t.Root, reference.Path), nil
}

// checkOld returns the mode of the file to replace, after it compares the
// file's digest with want. A zero want checks nothing.
func checkOld(path string, want [32]byte) (fs.FileMode, error) {
	info, err := os.Stat(path)
	if errors.Is(err, fs.ErrNotExist) {
		if want != [32]byte{} {
			return 0, staleError()
		}

		return newFileMode, nil
	} else if err != nil {
		return 0, fmt.Errorf("local: stat %s: %w", path, err)
	}

	if want == [32]byte{} {
		return info.Mode().Perm(), nil
	}

	raw, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		return 0, fmt.Errorf("local: read %s: %w", path, err)
	}

	if sha256.Sum256(raw) != want {
		return 0, staleError()
	}

	return info.Mode().Perm(), nil
}

func staleError() *write.Error {
	return &write.Error{Stage: write.StageWrite, Code: write.CodeStale, Cause: write.ErrMoved, Findings: nil}
}

// replace writes body to a temporary file beside path and renames it over
// path, removing the temporary file when any step fails.
func replace(path string, body []byte, mode fs.FileMode) (err error) {
	tmp, err := os.CreateTemp(filepath.Dir(path), ".content-*")
	if err != nil {
		return fmt.Errorf("local: create a temporary file: %w", err)
	}

	defer func() {
		if err != nil {
			err = errors.Join(err, os.Remove(tmp.Name()))
		}
	}()

	_, err = tmp.Write(body)
	if err == nil {
		err = tmp.Chmod(mode)
	}

	if err == nil {
		err = tmp.Sync()
	}

	closeErr := tmp.Close()
	if err == nil {
		err = closeErr
	}

	if err == nil {
		err = os.Rename(tmp.Name(), path)
	}

	if err != nil {
		return fmt.Errorf("local: replace %s: %w", path, err)
	}

	return nil
}
