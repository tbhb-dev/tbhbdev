// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package machine applies the issue admission workflow's transition policy.
package machine

import (
	"fmt"
	"slices"

	table "go.tbhb.dev/tbhbdev/factory/workflows/internal/machine"
)

// State describes the admission stage or terminal outcome for an issue.
type State string

// States cover intake, reading, gate verification, Cedar decisions, reservation, and terminal outcomes.
const (
	Receive        State = "Receive"
	ReadIssue      State = "ReadIssue"
	Waiting        State = "Waiting"
	CheckReadyGate State = "CheckReadyGate"
	SetReady       State = "SetReady"
	StartBuild     State = "StartBuild"
	Reserve        State = "Reserve"
	Reserved       State = "Reserved"
	Denied         State = "Denied"
	Closed         State = "Closed"
)

// EventKind identifies an observation processed by the issue admission machine.
type EventKind string

// Event kinds cover triggers, issue reads, gate checks, Cedar verdicts, reservations, and evidence changes.
const (
	TriggerReceived   EventKind = "trigger_received"
	IssueClosed       EventKind = "issue_closed"
	IssueWaiting      EventKind = "issue_waiting"
	IssueReady        EventKind = "issue_ready"
	ReadyGateChecked  EventKind = "ready_gate_checked"
	SetReadyAllowed   EventKind = "set_ready_allowed"
	SetReadyDenied    EventKind = "set_ready_denied"
	StartBuildAllowed EventKind = "start_build_allowed"
	StartBuildDenied  EventKind = "start_build_denied"
	ReserveSucceeded  EventKind = "reserve_succeeded"
	BlockerChanged    EventKind = "blocker_changed"
	RevisionChanged   EventKind = "revision_changed"
)

// Event is an observation from the issue admission workflow.
type Event struct {
	Kind        EventKind
	Trigger     string
	Revision    string
	Route       string
	ReadyGateOK bool
}

// ReadyRead records the revision and route observed on an issue ready read.
type ReadyRead struct {
	Revision string
	Route    string
}

// Proof holds the active admission evidence for the current trigger and revision.
type Proof struct {
	Trigger     string
	Revision    string
	Route       string
	Valid       bool
	ReadyGateOK bool
}

// Snapshot holds the issue admission machine state after the last observation.
type Snapshot struct {
	seenTriggers     []string
	FirstReady       ReadyRead
	State            State
	Trigger          string
	expectedRevision string
	Proof            Proof
}

// New starts at Receive waiting for an admission trigger.
func New() Snapshot {
	var snap Snapshot

	snap.State = Receive

	return snap
}

// Step applies an observation to the snapshot.
func (s Snapshot) Step(event Event) (Snapshot, error) {
	rows, err := transitionTable().Candidates(s.State, event.Kind)
	if err != nil {
		return s, fmt.Errorf("advance issue: %w", err)
	}

	row := rows[0]
	if row.Ignore || !s.canApply(event) {
		return s, nil
	}

	s.State = row.To

	return s.apply(event), nil
}

func (s Snapshot) canApply(event Event) bool {
	activeTrigger := event.Trigger != "" && event.Trigger == s.Trigger
	matchesRev := s.expectedRevision == "" || event.Revision == s.expectedRevision
	activeProof := s.Proof.Valid && activeTrigger && event.Revision == s.Proof.Revision
	revChanged := event.Revision != "" && event.Revision != s.Proof.Revision &&
		event.Revision != s.expectedRevision

	eligible := map[EventKind]bool{
		TriggerReceived:   event.Trigger != "" && !slices.Contains(s.seenTriggers, event.Trigger),
		IssueClosed:       activeTrigger,
		IssueWaiting:      activeTrigger && matchesRev,
		IssueReady:        activeTrigger && event.Revision != "" && event.Route != "" && matchesRev,
		ReadyGateChecked:  activeProof,
		SetReadyAllowed:   activeProof && s.Proof.ReadyGateOK,
		SetReadyDenied:    activeProof,
		StartBuildAllowed: activeProof && s.Proof.ReadyGateOK,
		StartBuildDenied:  activeProof,
		ReserveSucceeded:  activeProof && s.Proof.ReadyGateOK,
		BlockerChanged:    true,
		RevisionChanged:   revChanged,
	}

	return eligible[event.Kind]
}

func (s Snapshot) apply(event Event) Snapshot {
	var noProof Proof

	switch event.Kind {
	case TriggerReceived:
		s.Trigger = event.Trigger
		s.seenTriggers = slices.Concat(s.seenTriggers, []string{event.Trigger})
		s.Proof, s.expectedRevision = noProof, ""
	case IssueReady:
		if s.FirstReady.Route == "" {
			s.FirstReady = ReadyRead{Revision: event.Revision, Route: event.Route}
		}

		s.Proof = Proof{
			Trigger: s.Trigger, Revision: event.Revision, Route: s.FirstReady.Route, Valid: true, ReadyGateOK: false,
		}
		s.expectedRevision = ""
	case ReadyGateChecked:
		s.Proof.ReadyGateOK = event.ReadyGateOK
	case SetReadyDenied, StartBuildDenied:
		s.Proof, s.Trigger, s.expectedRevision = noProof, "", ""
	case BlockerChanged:
		s.Proof = noProof
	case RevisionChanged:
		s.Proof, s.expectedRevision = noProof, event.Revision
	case IssueClosed, IssueWaiting:
		s.Proof, s.expectedRevision = noProof, ""
	case SetReadyAllowed, StartBuildAllowed, ReserveSucceeded:
	}

	return s
}

func transitionTable() table.Table[State, EventKind] {
	kinds := [...]EventKind{
		TriggerReceived, IssueClosed, IssueWaiting, IssueReady, ReadyGateChecked, SetReadyAllowed,
		SetReadyDenied, StartBuildAllowed, StartBuildDenied, ReserveSucceeded, BlockerChanged, RevisionChanged,
	}

	const nop State = ""

	type row [len(kinds)]State

	states := [...]struct {
		from State
		to   row
	}{
		{Receive, row{ReadIssue}},
		{ReadIssue, row{ReadIssue, Closed, Waiting, CheckReadyGate, nop, nop, nop, nop, nop, nop, nop, ReadIssue}},
		{Waiting, row{ReadIssue, nop, nop, nop, nop, nop, nop, nop, nop, nop, ReadIssue, ReadIssue}},
		{CheckReadyGate, row{ReadIssue, nop, nop, nop, SetReady, nop, nop, nop, nop, nop, ReadIssue, ReadIssue}},
		{SetReady, row{ReadIssue, nop, nop, nop, nop, StartBuild, Denied, nop, nop, nop, ReadIssue, ReadIssue}},
		{StartBuild, row{ReadIssue, nop, nop, nop, nop, nop, nop, Reserve, Denied, nop, ReadIssue, ReadIssue}},
		{Reserve, row{ReadIssue, nop, nop, nop, nop, nop, nop, nop, nop, Reserved, ReadIssue, ReadIssue}},
		{Denied, row{ReadIssue}},
		{Reserved, row{}},
		{Closed, row{}},
	}

	rows := make(table.Table[State, EventKind], 0, len(states)*len(kinds))
	for _, state := range states {
		for index, kind := range kinds {
			entry := table.Row[State, EventKind]{From: state.from, Event: kind, To: state.to[index], Ignore: false}
			if entry.To == nop {
				entry = table.Ignored(state.from, kind)
			}

			rows = append(rows, entry)
		}
	}

	return rows
}
