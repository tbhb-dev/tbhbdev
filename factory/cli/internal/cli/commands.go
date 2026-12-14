// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/guard"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/memory"
)

// Commands returns the commands that run before the Cobra root parses arguments.
func Commands() map[string]Command {
	return map[string]Command{"guard": runGuard, "memory": runMemory}
}

// runGuard runs a hook guard. A hook payload is read from stdin and the reply written to stdout.
func runGuard(_ context.Context, command CommandInvocation) int {
	inv := command.Invocation

	err := guard.Run(inv.Args, inv.Stdin, inv.Stdout)
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	return exitOK
}

// runMemory runs a memory command. A note is read from stdin and the record's ID written to stdout.
func runMemory(_ context.Context, command CommandInvocation) int {
	inv := command.Invocation

	dir, err := pendingDir()
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	err = memory.Run(inv.Args, inv.Stdin, inv.Stdout, pendingStore(dir))
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	return exitOK
}

// pendingDir returns the folder that holds pending memory records, inside the user's home.
func pendingDir() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("find pending memory folder: %w", err)
	}

	return filepath.Join(home, ".tbhbdev", "memory", "pending"), nil
}

const (
	dirMode  = 0o750
	fileMode = 0o600
)

// pendingStore returns a store that writes each record as <id>.json in dir. The file is written under
// a temporary name and renamed, so a failed write leaves no partial record behind.
func pendingStore(dir string) memory.Store {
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
