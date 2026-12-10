// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package escalations

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"
)

// AnswerRow records an answer shared by every session key.
type AnswerRow struct {
	Time time.Time `json:"time"`
	Kind string    `json:"kind"`
	Note string    `json:"note,omitempty"`
	ID   int64     `json:"id"`
}

// Toolset acknowledges escalations in the source's shared answers.
type Toolset struct {
	Source interface {
		Source
		RecordAnswer(ctx context.Context, row AnswerRow) error
	}
}

// errUnknownID is returned, wrapped with the open ids, for an id that is not an open item.
var errUnknownID = errors.New("unknown escalation id")

// Ack refuses an unknown id and returns the open ids. Otherwise it records a shared answer.
func (t Toolset) Ack(ctx context.Context, itemID int64, note string) error {
	items, err := t.Source.Items(ctx, 0)
	if err != nil {
		return fmt.Errorf("read inbox: %w", err)
	}

	open := make([]int64, 0, len(items))
	for _, item := range items {
		open = append(open, item.ID)
	}

	if !slices.Contains(open, itemID) {
		return fmt.Errorf("%w %d; open ids: %v", errUnknownID, itemID, open)
	}

	err = t.Source.RecordAnswer(ctx, AnswerRow{ID: itemID, Kind: "ack", Note: note, Time: time.Now()})
	if err != nil {
		return fmt.Errorf("record answer: %w", err)
	}

	return nil
}

// RecordAnswer appends and syncs the answer to the file shared by all keys.
func (f FileSource) RecordAnswer(_ context.Context, row AnswerRow) error {
	file, err := os.OpenFile(f.AnswersPath, os.O_APPEND|os.O_CREATE|os.O_WRONLY, fileMode)
	if err != nil {
		return fmt.Errorf("open answers: %w", err)
	}

	defer func() { _ = file.Close() }()

	err = json.NewEncoder(file).Encode(row)
	if err == nil {
		err = file.Sync()
	}

	if err != nil {
		return fmt.Errorf("write answers: %w", err)
	}

	return nil
}

// answeredIDs returns the ids of items that never notify: answered in the inbox or by a row in the answers file.
// A missing answers file is no answers, and rows that are not valid are skipped.
func answeredIDs(path string, items []Item) (map[int64]bool, error) {
	data, err := os.ReadFile(filepath.Clean(path))
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		return nil, fmt.Errorf("read answers: %w", err)
	}

	answered := map[int64]bool{}
	for _, item := range items {
		answered[item.ID] = answered[item.ID] || item.Answered
	}

	for line := range strings.Lines(string(data)) {
		var row AnswerRow
		if json.Unmarshal([]byte(line), &row) == nil && row.ID > 0 {
			answered[row.ID] = true
		}
	}

	return answered, nil
}
