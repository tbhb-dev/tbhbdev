// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package machine_test

import (
	"errors"
	"os"
	"slices"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/machine"
)

type state string

const (
	queued state = "queued"
	merged state = "merged"
)

type event string

const (
	approve event = "approve"
	refresh event = "refresh"
)

func completeTable() machine.Table[state, event] {
	return machine.Table[state, event]{
		{From: queued, Event: approve, To: merged, Ignore: false},
		{From: queued, Event: refresh, To: queued, Ignore: false},
		machine.Ignored(merged, approve),
		machine.Ignored(merged, refresh),
	}
}

func TestCheckTotal(t *testing.T) {
	t.Parallel()

	table := completeTable()
	states := []state{queued, merged}
	events := []event{approve, refresh}

	err := table.CheckTotal(states, events)
	if err != nil {
		t.Fatalf("complete table: %v", err)
	}

	missing := table[:len(table)-1]
	err = missing.CheckTotal(states, events)

	if !errors.Is(err, machine.ErrNoRow) || !strings.Contains(err.Error(), `state "merged", event "refresh"`) {
		t.Fatalf("missing pair: got %v, want ErrNoRow with the merged state and refresh event", err)
	}
}

func TestCandidates(t *testing.T) {
	t.Parallel()

	table := completeTable()
	alternative := machine.Row[state, event]{From: queued, Event: approve, To: queued, Ignore: false}
	table = append(table, alternative)

	got, err := table.Candidates(queued, approve)
	if err != nil {
		t.Fatal(err)
	}

	want := []machine.Row[state, event]{table[0], alternative}
	if !slices.Equal(got, want) {
		t.Fatalf("candidates: got %v, want %v", got, want)
	}

	got, err = table.Candidates(merged, refresh)
	if err != nil || len(got) != 1 || !got[0].Ignore || got[0].To != merged {
		t.Fatalf("ignored pair: got %v, %v, want an ignored row in the merged state", got, err)
	}
}

func TestMermaid(t *testing.T) {
	t.Parallel()

	want, err := os.ReadFile("testdata/complete.mmd")
	if err != nil {
		t.Fatal(err)
	}

	if got := completeTable().Mermaid(); got != string(want) {
		t.Fatalf("diagram mismatch\ngot:\n%s\nwant:\n%s", got, want)
	}
}
