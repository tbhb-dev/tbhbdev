// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package pendingstore keeps pending memory records as JSON files in the user's home.
package pendingstore

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
)

const (
	dirMode  os.FileMode = 0o750
	fileMode os.FileMode = 0o600
)

// Dir returns the folder that holds pending memory records, inside the user's home.
func Dir() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("find pending memory folder: %w", err)
	}

	return filepath.Join(home, ".tbhbdev", "memory", "pending"), nil
}

// Store returns a function that writes each record as <recordID>.json in dir. The file is written under a
// temporary name and renamed, so a failed write leaves no partial record behind.
func Store(dir string) func(recordID string, data []byte) error {
	return func(recordID string, data []byte) error {
		err := os.MkdirAll(dir, dirMode)
		if err != nil {
			return fmt.Errorf("create pending folder: %w", err)
		}

		temp, err := os.CreateTemp(dir, ".pending-*.tmp")
		if err != nil {
			return fmt.Errorf("create temporary file: %w", err)
		}

		err = publish(temp, data, filepath.Join(dir, recordID+".json"))
		if err != nil {
			removeErr := os.Remove(temp.Name())
			if removeErr != nil && !errors.Is(removeErr, fs.ErrNotExist) {
				err = errors.Join(err, removeErr)
			}

			return fmt.Errorf("write record: %w", err)
		}

		return nil
	}
}

// publish fills the temporary file with data, closes it and renames it to path.
func publish(temp *os.File, data []byte, path string) error {
	_, err := temp.Write(data)

	closeErr := temp.Close()
	if err == nil {
		err = closeErr
	}

	if err == nil {
		err = os.Chmod(temp.Name(), fileMode)
	}

	if err == nil {
		err = os.Rename(temp.Name(), path)
	}

	if err != nil {
		return fmt.Errorf("publish record: %w", err)
	}

	return nil
}
