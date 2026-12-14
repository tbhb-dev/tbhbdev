// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package memory holds the memory commands. Create records a note as a pending change that the
// hourly propagation run sends to the store.
package memory

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/memory"
)

const (
	dirMode  = 0o750
	fileMode = 0o600
)

// ErrUsage marks a memory invocation the command does not know.
var ErrUsage = errors.New("usage: tbhbdev-next memory create")

// Run runs the memory command that args name, `create`. It reads the note from stdin, records it
// as one pending file in dir and writes the record's ID to out.
func Run(args []string, stdin io.Reader, out io.Writer, dir string) error {
	if len(args) != 1 || args[0] != "create" {
		return ErrUsage
	}

	note, err := io.ReadAll(stdin)
	if err != nil {
		return fmt.Errorf("read note: %w", err)
	}

	record, err := memory.NewCreate(string(note))
	if err != nil {
		return fmt.Errorf("create memory: %w", err)
	}

	err = write(dir, record)
	if err != nil {
		return fmt.Errorf("record pending note: %w", err)
	}

	_, err = fmt.Fprintln(out, record.ID())
	if err != nil {
		return fmt.Errorf("write result: %w", err)
	}

	return nil
}

// write stores the record as <id>.json in dir. The file is written under a temporary name and
// renamed, so a failed write leaves no partial record behind.
func write(dir string, record memory.Pending) error {
	data, err := json.Marshal(record)
	if err != nil {
		return fmt.Errorf("encode record: %w", err)
	}

	err = os.MkdirAll(dir, dirMode)
	if err != nil {
		return fmt.Errorf("create pending folder: %w", err)
	}

	temp, err := os.CreateTemp(dir, ".pending-*.tmp")
	if err != nil {
		return fmt.Errorf("create temporary file: %w", err)
	}

	_, err = temp.Write(data)

	closeErr := temp.Close()
	if err == nil {
		err = closeErr
	}

	if err == nil {
		err = os.Chmod(temp.Name(), fileMode)
	}

	if err == nil {
		err = os.Rename(temp.Name(), filepath.Join(dir, record.ID()+".json"))
	}

	if err != nil {
		_ = os.Remove(temp.Name())

		return fmt.Errorf("write record: %w", err)
	}

	return nil
}
