// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package machine applies the pull request workflow's transition policy.
package machine

import (
	"fmt"
	"slices"
	"time"

	table "go.tbhb.dev/tbhbdev/factory/workflows/internal/machine"
)

// State describes the next work for the PR or how the workflow ended.
type State string

// States cover intake, review, repair, merge, and terminal outcomes.
const (
	Gate      State = "Gate"
	Review    State = "Review"
	Fix       State = "Fix"
	Merge     State = "Merge"
	Merged    State = "Merged"
	Closed    State = "Closed"
	Exhausted State = "Exhausted"
	Timeout   State = "Timeout"
)

// EventKind identifies an observation the machine can process.
type EventKind string

// Event kinds distinguish gate, review, and merge observations from PR and timer wakes.
const (
	GateChecked     EventKind = "gate_checked"
	HeadPushed      EventKind = "head_pushed"
	ReviewStarted   EventKind = "review_started"
	ReviewGo        EventKind = "review_go"
	ReviewBlock     EventKind = "review_block"
	MergeSucceeded  EventKind = "merge_succeeded"
	MergeRefused    EventKind = "merge_refused"
	PRClosed        EventKind = "pr_closed"
	DeadlineReached EventKind = "deadline_reached"
)

const blockLimit = 3

// GateStatus records the review prerequisites observed together for a head.
type GateStatus struct {
	Draft        bool
	Oversize     bool
	ChecksPassed bool
}

// Event is an observation from the workflow. Review and merge events name the
// head and review run they concern. GateChecked carries the head's prerequisites.
type Event struct {
	Kind  EventKind
	Head  string
	RunID string
	Gate  GateStatus
}

type reviewRun struct {
	head  string
	runID string
}

// Snapshot is the PR state after the last observation. Merge carries a go
// judgment for Head from RunID. Deadline is fixed at intake.
type Snapshot struct {
	Deadline time.Time
	State    State
	Head     string
	RunID    string

	// A repeated start for a previously accepted run cannot restore its verdict.
	startedRuns []reviewRun
	Blocks      int
}

// New starts at the gate with the deadline chosen at intake.
func New(head string, deadline time.Time) Snapshot {
	return Snapshot{Deadline: deadline, State: Gate, Head: head, RunID: "", startedRuns: nil, Blocks: 0}
}

// Step applies an observation using the caller's clock. At the deadline, an
// active PR times out before processing any further observation.
func (s Snapshot) Step(now time.Time, event Event) (Snapshot, error) {
	kind := event.Kind
	expired := !now.Before(s.Deadline)

	if expired {
		kind = DeadlineReached
	}

	matchingHead := event.Head == s.Head
	hasRun := event.RunID != ""
	run := reviewRun{head: event.Head, runID: event.RunID}
	activeRun := hasRun && run == (reviewRun{head: s.Head, runID: s.RunID})
	ready := event.Gate == (GateStatus{Draft: false, Oversize: false, ChecksPassed: true})
	eligible := map[EventKind]bool{
		GateChecked:     matchingHead && ready,
		HeadPushed:      event.Head != "" && !matchingHead,
		ReviewStarted:   matchingHead && s.RunID == "" && !slices.Contains(s.startedRuns, run),
		ReviewGo:        activeRun,
		ReviewBlock:     activeRun,
		MergeSucceeded:  activeRun,
		MergeRefused:    activeRun,
		PRClosed:        true,
		DeadlineReached: expired,
	}

	rows, err := transitionTable(s.Blocks).Candidates(s.State, kind)
	if err != nil {
		return s, fmt.Errorf("advance PR: %w", err)
	}

	row := rows[0]
	if row.Ignore || !eligible[kind] {
		return s, nil
	}

	s.State = row.To

	switch kind {
	case HeadPushed:
		s.Head = event.Head
	case ReviewStarted:
		s.RunID = event.RunID
		s.startedRuns = slices.Concat(s.startedRuns, []reviewRun{run})
	case ReviewBlock:
		s.Blocks++
	case GateChecked, ReviewGo, MergeSucceeded, MergeRefused, PRClosed, DeadlineReached:
	}

	if !slices.Contains([]State{Review, Merge}, s.State) {
		s.RunID = ""
	}

	return s, nil
}

func transitionTable(blocks int) table.Table[State, EventKind] {
	blocked := Fix
	if blocks == blockLimit-1 {
		blocked = Exhausted
	}

	kinds := [...]EventKind{
		GateChecked, HeadPushed, ReviewStarted, ReviewGo, ReviewBlock,
		MergeSucceeded, MergeRefused, PRClosed, DeadlineReached,
	}

	const ignore State = ""

	states := [...]struct {
		from State
		to   [len(kinds)]State
	}{
		{Gate, [len(kinds)]State{Review, Gate, ignore, ignore, ignore, ignore, ignore, Closed, Timeout}},
		{Review, [len(kinds)]State{ignore, Gate, Review, Merge, blocked, ignore, ignore, Closed, Timeout}},
		{Fix, [len(kinds)]State{ignore, Gate, ignore, ignore, ignore, ignore, ignore, Closed, Timeout}},
		{Merge, [len(kinds)]State{ignore, Gate, ignore, ignore, ignore, Merged, Gate, Closed, Timeout}},
		{Merged, [len(kinds)]State{}},
		{Closed, [len(kinds)]State{}},
		{Exhausted, [len(kinds)]State{}},
		{Timeout, [len(kinds)]State{}},
	}

	rows := make(table.Table[State, EventKind], 0, len(states)*len(kinds))
	for _, state := range states {
		for i, kind := range kinds {
			row := table.Row[State, EventKind]{From: state.from, Event: kind, To: state.to[i], Ignore: false}
			if row.To == ignore {
				row = table.Ignored(state.from, kind)
			}

			rows = append(rows, row)
		}
	}

	return rows
}
