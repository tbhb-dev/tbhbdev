// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/memory"
	domain "go.tbhb.dev/tbhbdev/factory/cli/internal/domain/memory"
)

var errStore = errors.New("store failed")

// fakeStore keeps the records it is given in memory, keyed by ID.
type fakeStore struct {
	records map[string][]byte
	err     error
}

func (f *fakeStore) put(id string, data []byte) error {
	if f.err != nil {
		return f.err
	}

	if f.records == nil {
		f.records = map[string][]byte{}
	}

	f.records[id] = data

	return nil
}

func TestCreateRecordsOnePendingNote(t *testing.T) {
	t.Parallel()

	var (
		out   bytes.Buffer
		store fakeStore
	)

	err := memory.Run([]string{"create"}, strings.NewReader("  Prefer small PRs.\n"), &out, store.put)
	if err != nil {
		t.Fatalf("Run() = %v, want nil", err)
	}

	id := strings.TrimSpace(out.String())
	if len(store.records) != 1 || store.records[id] == nil {
		t.Fatalf("store = %v, want only record %s", store.records, id)
	}

	var record domain.Pending

	err = json.Unmarshal(store.records[id], &record)
	if err != nil {
		t.Fatalf("decode record: %v", err)
	}

	if record.Action != domain.Create || record.Body != "Prefer small PRs." || !strings.HasPrefix(record.Path, "shared/") {
		t.Errorf("record = %+v, want a shared create of the trimmed note", record)
	}

	if record.ID() != id {
		t.Errorf("record ID = %s, want printed ID %s", record.ID(), id)
	}
}

func TestCreateRefusesEmptyInputAndLeavesNoRecord(t *testing.T) {
	t.Parallel()

	var store fakeStore

	err := memory.Run([]string{"create"}, strings.NewReader(" \n\t"), &bytes.Buffer{}, store.put)
	if !errors.Is(err, domain.ErrEmpty) {
		t.Fatalf("Run() = %v, want ErrEmpty", err)
	}

	if len(store.records) != 0 {
		t.Errorf("store = %v, want no record after an empty note", store.records)
	}
}

func TestCreateReportsStoreFailure(t *testing.T) {
	t.Parallel()

	store := fakeStore{err: errStore}

	var out bytes.Buffer

	err := memory.Run([]string{"create"}, strings.NewReader("blocked note"), &out, store.put)
	if !errors.Is(err, errStore) {
		t.Fatalf("Run() = %v, want the store failure", err)
	}

	if out.Len() != 0 {
		t.Errorf("output = %q, want none after a failed write", out.String())
	}
}

func TestRunRejectsBadArguments(t *testing.T) {
	t.Parallel()

	var store fakeStore

	for _, args := range [][]string{nil, {"edit"}, {"create", "extra"}} {
		err := memory.Run(args, strings.NewReader("note"), &bytes.Buffer{}, store.put)
		if !errors.Is(err, memory.ErrUsage) {
			t.Errorf("args %v: err = %v, want ErrUsage", args, err)
		}
	}
}
