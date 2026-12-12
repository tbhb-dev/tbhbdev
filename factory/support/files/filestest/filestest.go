// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package filestest is an in-memory stand-in for the files package, for tests
// of code that writes files.
//
// # Production callers
//
// None.
//
// # Test callers
//
// factory/support/files/filestest.
//
// # Planned consumers
//
// Tests for the Go issue store, run records, and installer when they adopt
// files.
package filestest

import (
	"os"
	"sync"
)

// Fake keeps written files in memory. Its WriteAtomic has the contract of
// files.WriteAtomic: a failed write leaves the old content. The zero value is
// ready to use, and a Fake is safe for concurrent use.
type Fake struct {
	fail  error
	files map[string][]byte
	mu    sync.Mutex
}

// FailNext makes the next WriteAtomic return err and change nothing.
func (f *Fake) FailNext(err error) {
	f.mu.Lock()
	defer f.mu.Unlock()

	f.fail = err
}

// WriteAtomic stores a copy of data at path.
func (f *Fake) WriteAtomic(path string, data []byte, _ os.FileMode) error {
	f.mu.Lock()
	defer f.mu.Unlock()

	err := f.fail
	if err != nil {
		f.fail = nil

		return err
	}

	if f.files == nil {
		f.files = map[string][]byte{}
	}

	f.files[path] = append([]byte(nil), data...)

	return nil
}

// Read returns a copy of the content at path and whether the file exists.
func (f *Fake) Read(path string) ([]byte, bool) {
	f.mu.Lock()
	defer f.mu.Unlock()

	data, ok := f.files[path]

	return append([]byte(nil), data...), ok
}
