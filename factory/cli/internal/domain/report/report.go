// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package report compares immutable loop and workflow evidence read-only.
package report

import (
	"bytes"
	"cmp"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"
	"time"
)

const (
	// SchemaVersion identifies the JSON output schema of the comparison report.
	SchemaVersion = 1
	// SupportedVersion is the newest extract layout version this reader accepts.
	SupportedVersion = 1
	// EngineLoop names the incumbent loop execution engine.
	EngineLoop = "loop"
	// EngineWorkflow names the Temporal workflow execution engine.
	EngineWorkflow = "workflow"
)

var (
	// ErrUnsupportedVersion reports an extract version newer than SupportedVersion.
	ErrUnsupportedVersion = errors.New("unsupported extract version")
	// ErrDecode reports malformed JSON or NDJSON input.
	ErrDecode = errors.New("decode input")
)

// Extract is an immutable snapshot of loop and workflow receipts.
type Extract struct {
	AsOf       time.Time   `json:"asOf,omitzero"`
	Workflows  []Workflow  `json:"workflows"`
	Runs       []Run       `json:"runs"`
	Admissions []Admission `json:"admissions"`
	Version    int         `json:"version"`
}

// Workflow is a workflow execution receipt.
type Workflow struct {
	WorkflowID string `json:"workflowId"`
	Engine     string `json:"engine"`
}

// Run is an agent run receipt with terminal state.
type Run struct {
	TerminalAt time.Time `json:"terminalAt"`
	RunID      string    `json:"runId"`
	Engine     string    `json:"engine"`
}

// Event is a skeleton pr_ended event.
type Event struct {
	MergedAt time.Time `json:"mergedAt,omitzero"`
	EventID  string    `json:"eventId"`
	Engine   string    `json:"engine"`
	MergeKey MergeKey  `json:"mergeKey,omitzero"`
}

// Admission pairs loop and workflow receipts for one admission check.
type Admission struct {
	FollowUp       FollowUp `json:"followUp,omitzero"`
	ID             string   `json:"id"`
	LoopRunID      string   `json:"loopRunId"`
	WorkflowID     string   `json:"workflowId"`
	EventID        string   `json:"eventId"`
	LoopPassed     bool     `json:"loopPassed"`
	WorkflowPassed bool     `json:"workflowPassed"`
}

// Report is the deterministic read-only cutover comparison output.
type Report struct {
	EngineEvidence   map[string]EngineEvidence `json:"engineEvidence"`
	Discrepancies    []Discrepancy             `json:"discrepancies"`
	MergeWindow      MergeWindow               `json:"mergeWindow"`
	Unknowns         UnknownSummary            `json:"unknowns"`
	Admissions       AdmissionSummary          `json:"admissions"`
	Dedup            DedupSummary              `json:"dedup"`
	SchemaVersion    int                       `json:"schemaVersion"`
	MatchedExposure  int                       `json:"matchedExposure"`
	ReadOnly         bool                      `json:"readOnly"`
	HasDiscrepancies bool                      `json:"hasDiscrepancies"`
}

// DedupSummary counts duplicate and conflicting IDs removed before comparison.
type DedupSummary struct {
	DuplicateWorkflows int `json:"duplicateWorkflows"`
	DuplicateRuns      int `json:"duplicateRuns"`
	DuplicateEvents    int `json:"duplicateEvents"`
	ConflictingIDs     int `json:"conflictingIds"`
}

// AdmissionSummary summarizes admission replay and missing-link credit withholding.
type AdmissionSummary struct {
	MissingLinks   []string `json:"missingLinks"`
	Total          int      `json:"total"`
	Linked         int      `json:"linked"`
	JointPasses    int      `json:"jointPasses"`
	WithheldCredit int      `json:"withheldCredit"`
}

// UnknownSummary aggregates unverified or missing evidence items by category.
type UnknownSummary struct {
	Counts map[string]int `json:"counts"`
	Items  []string       `json:"items"`
	Total  int            `json:"total"`
}

// Discrepancy names one observed divergence or unverified link.
type Discrepancy struct {
	Kind   string `json:"kind"`
	Key    string `json:"key"`
	Detail string `json:"detail"`
}

type collector struct {
	asOf          time.Time
	evidence      map[string]EngineEvidence
	counts        map[string]int
	discrepancies []Discrepancy
	items         []string
	unknownTotal  int
	exposure      int
}

func (c *collector) unknown(kind, item string) {
	c.counts[kind]++
	c.unknownTotal++
	c.items = append(c.items, item)
}

func (c *collector) discrepancy(kind, key, detail string) {
	c.discrepancies = append(c.discrepancies, Discrepancy{Kind: kind, Key: key, Detail: detail})
}

// DecodeExtract parses a JSON extract and rejects versions newer than SupportedVersion.
func DecodeExtract(raw []byte) (Extract, error) {
	var extract Extract

	err := json.Unmarshal(raw, &extract)
	if err != nil {
		return Extract{}, fmt.Errorf("%w extract: %w", ErrDecode, err)
	}

	if extract.Version > SupportedVersion {
		return Extract{}, fmt.Errorf("%w: got %d, max %d", ErrUnsupportedVersion, extract.Version, SupportedVersion)
	}

	return extract, nil
}

// DecodeEvents parses skeleton pr_ended events from a JSON array or JSON Lines input.
func DecodeEvents(raw []byte) ([]Event, error) {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 {
		return nil, nil
	}

	var events []Event

	if trimmed[0] == '[' {
		err := json.Unmarshal(trimmed, &events)
		if err != nil {
			return nil, fmt.Errorf("%w events: %w", ErrDecode, err)
		}

		return events, nil
	}

	for line := range strings.SplitSeq(string(trimmed), "\n") {
		if text := strings.TrimSpace(line); text != "" {
			var event Event

			err := json.Unmarshal([]byte(text), &event)
			if err != nil {
				return nil, fmt.Errorf("%w event: %w", ErrDecode, err)
			}

			events = append(events, event)
		}
	}

	return events, nil
}

// Compare runs a deterministic read-only comparison over an extract and skeleton pr_ended events.
func Compare(extract Extract, events []Event) Report {
	var state collector

	var loopEvidence, workflowEvidence EngineEvidence

	loopEvidence.GuardTrend = make(map[string]Guards)
	workflowEvidence.GuardTrend = make(map[string]Guards)
	state.asOf = extract.AsOf.UTC()
	state.counts = make(map[string]int)
	state.evidence = map[string]EngineEvidence{EngineLoop: loopEvidence, EngineWorkflow: workflowEvidence}

	// Equal instants written with different offsets must compare equal when deduplicating.
	extractRuns := slices.Clone(extract.Runs)
	for idx := range extractRuns {
		extractRuns[idx].TerminalAt = extractRuns[idx].TerminalAt.UTC()
	}

	utcEvents := slices.Clone(events)
	for idx := range utcEvents {
		utcEvents[idx].MergedAt = utcEvents[idx].MergedAt.UTC()
	}

	wfs, dupWf, badWf := dedup(extract.Workflows, func(w Workflow) string { return w.WorkflowID }, "workflow", &state)
	runs, dupRun, badRun := dedup(extractRuns, func(r Run) string { return r.RunID }, "run", &state)
	evts, dupEvt, badEvt := dedup(utcEvents, func(e Event) string { return e.EventID }, "event", &state)
	merges := state.compareMerges(evts)
	adm := replayAdmissions(extract.Admissions, wfs, runs, evts, &state)

	for runID, run := range runs {
		if run.TerminalAt.IsZero() {
			state.unknown("lost_terminal", "lost_terminal:"+runID)
		}
	}

	slices.Sort(state.items)
	slices.SortFunc(state.discrepancies, func(a, b Discrepancy) int {
		return cmp.Or(cmp.Compare(a.Kind, b.Kind), cmp.Compare(a.Key, b.Key), cmp.Compare(a.Detail, b.Detail))
	})

	return Report{
		EngineEvidence:  state.evidence,
		Discrepancies:   state.discrepancies,
		MergeWindow:     merges,
		Unknowns:        UnknownSummary{Counts: state.counts, Items: state.items, Total: state.unknownTotal},
		Admissions:      adm,
		MatchedExposure: state.exposure,
		Dedup: DedupSummary{
			DuplicateWorkflows: dupWf, DuplicateRuns: dupRun,
			DuplicateEvents: dupEvt, ConflictingIDs: badWf + badRun + badEvt,
		},
		SchemaVersion: SchemaVersion, ReadOnly: true, HasDiscrepancies: len(state.discrepancies) > 0,
	}
}

func dedup[T comparable](items []T, key func(T) string, kind string, state *collector) (map[string]T, int, int) {
	kept, conflicted, dups := make(map[string]T, len(items)), make(map[string]bool), 0

	for _, item := range items {
		recordID := key(item)
		if recordID == "" {
			state.unknown("empty_id", "empty_id:"+kind)

			continue
		}

		if prev, exists := kept[recordID]; !exists {
			kept[recordID] = item
		} else if dups++; prev != item && !conflicted[recordID] {
			conflicted[recordID] = true

			state.unknown("conflicting_id", "conflict:"+kind+":"+recordID)
			state.discrepancy("conflicting_id", kind+":"+recordID, "conflicting duplicate records")
		}
	}

	for recordID := range conflicted {
		delete(kept, recordID)
	}

	return kept, dups, len(conflicted)
}

func replayAdmissions(
	admissions []Admission, workflows map[string]Workflow, runs map[string]Run,
	events map[string]Event, state *collector,
) AdmissionSummary {
	sorted := slices.Clone(admissions)
	slices.SortFunc(sorted, func(a, b Admission) int { return cmp.Compare(a.ID, b.ID) })

	var summary AdmissionSummary

	summary.Total = len(sorted)

	for _, adm := range sorted {
		if reasons := missingReasons(adm, workflows, runs, events); len(reasons) > 0 {
			summary.WithheldCredit++
			summary.MissingLinks = append(summary.MissingLinks, adm.ID+":"+strings.Join(reasons, ","))
			state.unknown("missing_link", "missing_link:"+adm.ID)
			state.discrepancy("admission_missing_link", adm.ID, strings.Join(reasons, ","))

			continue
		}

		summary.Linked++

		state.observeAdmission(adm)

		if adm.LoopPassed && adm.WorkflowPassed {
			summary.JointPasses++
		} else if adm.LoopPassed != adm.WorkflowPassed {
			state.discrepancy("admission_engine_mismatch", adm.ID,
				fmt.Sprintf("loop=%v workflow=%v", adm.LoopPassed, adm.WorkflowPassed))
		}
	}

	return summary
}

func missingReasons(
	adm Admission, workflows map[string]Workflow, runs map[string]Run, events map[string]Event,
) []string {
	var reasons []string

	if _, ok := runs[adm.LoopRunID]; adm.LoopRunID == "" || !ok {
		reasons = append(reasons, "loop_run")
	}

	if _, ok := workflows[adm.WorkflowID]; adm.WorkflowID == "" || !ok {
		reasons = append(reasons, "workflow")
	}

	if _, ok := events[adm.EventID]; adm.EventID == "" || !ok {
		reasons = append(reasons, "pr_ended_event")
	}

	return reasons
}
