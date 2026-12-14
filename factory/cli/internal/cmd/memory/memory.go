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

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/pendingnote"
)

// Store persists one pending record. It receives the record's ID and its JSON encoding, and either
// keeps the whole record or returns an error and keeps nothing.
type Store func(id string, data []byte) error

// ErrUsage marks a memory invocation the command does not know.
var ErrUsage = errors.New("usage: tbhbdev-next memory create")

// Run runs the memory command that args name, `create`. It reads the note from stdin, records it
// as one pending record in store and writes the record's ID to out.
func Run(args []string, stdin io.Reader, out io.Writer, store Store) error {
	if len(args) != 1 || args[0] != "create" {
		return ErrUsage
	}

	note, err := io.ReadAll(stdin)
	if err != nil {
		return fmt.Errorf("read note: %w", err)
	}

	record, err := pendingnote.NewCreate(string(note))
	if err != nil {
		return fmt.Errorf("create memory: %w", err)
	}

	data, err := json.Marshal(record)
	if err != nil {
		return fmt.Errorf("encode record: %w", err)
	}

	err = store(record.ID(), data)
	if err != nil {
		return fmt.Errorf("record pending note: %w", err)
	}

	_, err = fmt.Fprintln(out, record.ID())
	if err != nil {
		return fmt.Errorf("write result: %w", err)
	}

	return nil
}
