// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package report_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"reflect"
	"slices"
	"testing"
	"time"

	"pgregory.net/rapid"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/report"
)

const (
	wantDupWf      = 2
	wantCohort     = 7
	wantAdmissions = 10
	wantJoint      = 5
	wantWithheld   = 3
	wantUnknowns   = 13
)

func buildFixture() (report.Extract, []report.Event) {
	var noMerge report.MergeKey

	var noFollowUp report.FollowUp

	term := time.Unix(1, 0).UTC()
	workflows := make([]report.Workflow, 0, wantAdmissions)
	runs := make([]report.Run, 0, wantAdmissions)
	events := make([]report.Event, 0, wantAdmissions)
	adms := make([]report.Admission, 0, wantAdmissions)

	for idx := 1; idx <= wantCohort; idx++ {
		wfID, runID, evtID := fmt.Sprintf("w%d", idx), fmt.Sprintf("r%d", idx), fmt.Sprintf("e%d", idx)
		runTerm := term

		if idx == wantCohort {
			runTerm = time.Time{}
		}

		workflows = append(workflows, report.Workflow{WorkflowID: wfID, Engine: report.EngineWorkflow})
		runs = append(runs, report.Run{RunID: runID, Engine: report.EngineLoop, TerminalAt: runTerm})
		events = append(
			events,
			report.Event{EventID: evtID, Engine: report.EngineLoop, MergeKey: noMerge, MergedAt: time.Time{}},
		)
		adms = append(adms, report.Admission{
			ID: fmt.Sprintf("a%02d", idx), LoopRunID: runID, WorkflowID: wfID, EventID: evtID,
			LoopPassed: true, WorkflowPassed: idx <= wantJoint, FollowUp: noFollowUp,
		})
	}

	workflows = append(workflows, workflows[0],
		report.Workflow{WorkflowID: "wc", Engine: report.EngineWorkflow},
		report.Workflow{WorkflowID: "wc", Engine: report.EngineLoop})
	runs, events = append(runs, runs[0]), append(events, events[0])

	for _, adm := range [][4]string{{"a08", "x", "w1", "e1"}, {"a09", "r1", "x", "e1"}, {"a10", "r1", "w1", "x"}} {
		adms = append(adms, report.Admission{
			ID: adm[0], LoopRunID: adm[1], WorkflowID: adm[2], EventID: adm[3], LoopPassed: true, WorkflowPassed: true,
			FollowUp: noFollowUp,
		})
	}

	return report.Extract{
		AsOf: time.Time{}, Workflows: workflows, Runs: runs, Admissions: adms, Version: report.SupportedVersion,
	}, events
}

func TestCompareReport(t *testing.T) {
	t.Parallel()

	extIn, evtsIn := buildFixture()

	rawExtract, err := json.Marshal(extIn)
	if err != nil {
		t.Fatalf("Marshal extract: %v", err)
	}

	var ndjson bytes.Buffer

	for _, evt := range evtsIn {
		line, lineErr := json.Marshal(evt)
		if lineErr != nil {
			t.Fatalf("Marshal event: %v", lineErr)
		}

		ndjson.Write(append(line, '\n'))
	}

	extract, err := report.DecodeExtract(rawExtract)
	if err != nil {
		t.Fatalf("DecodeExtract: %v", err)
	}

	events, err := report.DecodeEvents(ndjson.Bytes())
	if err != nil {
		t.Fatalf("DecodeEvents: %v", err)
	}

	first, second := report.Compare(extract, events), report.Compare(extract, events)
	if !reflect.DeepEqual(first, second) || !first.ReadOnly || first.SchemaVersion != report.SchemaVersion {
		t.Fatalf("replay/header mismatch: %+v", first)
	}

	wantDedup := report.DedupSummary{
		DuplicateWorkflows: wantDupWf, DuplicateRuns: 1, DuplicateEvents: 1, ConflictingIDs: 1,
	}
	if first.Dedup != wantDedup {
		t.Errorf("dedup = %+v, want %+v", first.Dedup, wantDedup)
	}

	wantAdm := report.AdmissionSummary{
		MissingLinks: []string{"a08:loop_run", "a09:workflow", "a10:pr_ended_event"},
		Total:        wantAdmissions, Linked: wantCohort, JointPasses: wantJoint, WithheldCredit: wantWithheld,
	}
	if !reflect.DeepEqual(first.Admissions, wantAdm) || first.Unknowns.Total != wantUnknowns ||
		!first.HasDiscrepancies {
		t.Errorf("admissions/unknowns = %+v / %+v", first.Admissions, first.Unknowns)
	}
}

func TestMergeWindow(t *testing.T) {
	t.Parallel()

	var noMerge report.MergeKey

	end := time.Date(2026, time.January, 15, 0, 0, 0, 0, time.UTC)
	start := end.Add(-24 * time.Hour)
	key := report.MergeKey{Repository: "example/widgets", Number: 7, HeadSHA: "original"}
	otherHead, otherRepo, otherNumber := key, key, key
	otherHead.HeadSHA, otherRepo.Repository, otherNumber.Number = "new", "example/gadgets", 8
	loop, workflow := report.EngineLoop, report.EngineWorkflow
	events := []report.Event{
		{EventID: "a", Engine: loop, MergeKey: key, MergedAt: start},
		{EventID: "b", Engine: workflow, MergeKey: key, MergedAt: start},
		{EventID: "c", Engine: loop, MergeKey: key, MergedAt: start},
		{EventID: "d", Engine: loop, MergeKey: otherHead, MergedAt: start},
		{EventID: "e", Engine: workflow, MergeKey: otherRepo, MergedAt: start},
		{EventID: "f", Engine: loop, MergeKey: otherNumber, MergedAt: start},
		{EventID: "g", Engine: loop, MergeKey: otherRepo, MergedAt: end},
		{EventID: "h", Engine: workflow, MergeKey: otherHead, MergedAt: start.Add(-time.Nanosecond)},
		{EventID: "i", Engine: loop, MergeKey: noMerge, MergedAt: start},
		{EventID: "j", Engine: workflow, MergeKey: noMerge, MergedAt: time.Time{}},
	}
	extract := report.Extract{AsOf: end, Workflows: nil, Runs: nil, Admissions: nil, Version: report.SupportedVersion}
	result := report.Compare(extract, events)
	want := report.MergeWindow{
		Start: start, End: end, Matched: 1,
		LoopOnly: []report.MergeKey{otherHead, otherNumber}, WorkflowOnly: []report.MergeKey{otherRepo},
	}

	if !reflect.DeepEqual(result.MergeWindow, want) || len(result.Discrepancies) != 3 ||
		result.Unknowns.Counts["incomplete_merge"] != 2 || !result.HasDiscrepancies {
		t.Fatalf("comparison = %+v", result)
	}
}

func TestDay14Evidence(t *testing.T) {
	t.Parallel()

	extract, events := buildFixture()
	start := time.Date(2026, time.January, 1, 0, 0, 0, 0, time.UTC)
	deadline := start.AddDate(0, 0, 14)
	extract.AsOf = deadline.Add(time.Hour)
	checked, blocked := false, true

	var unknown report.Observation

	extract.Admissions[0].FollowUp = report.FollowUp{
		StartedAt: start,
		Loop:      report.Observation{EscapeAt: deadline, GuardBlocked: &blocked, ObservedThrough: time.Time{}},
		Workflow:  report.Observation{ObservedThrough: deadline, GuardBlocked: &checked, EscapeAt: time.Time{}},
	}
	extract.Admissions[1].FollowUp = report.FollowUp{
		StartedAt: start,
		Loop: report.Observation{
			ObservedThrough: extract.AsOf, EscapeAt: deadline.Add(time.Nanosecond), GuardBlocked: &checked,
		},
		Workflow: report.Observation{
			ObservedThrough: deadline.Add(-time.Nanosecond), EscapeAt: time.Time{}, GuardBlocked: nil,
		},
	}
	extract.Admissions[2].FollowUp = report.FollowUp{
		StartedAt: start.AddDate(0, 0, 1),
		Loop: report.Observation{
			EscapeAt: extract.AsOf.Add(time.Nanosecond), GuardBlocked: &blocked, ObservedThrough: time.Time{},
		},
		Workflow: unknown,
	}
	extract.Admissions[wantCohort].FollowUp = extract.Admissions[0].FollowUp

	result := report.Compare(extract, events)
	loop, workflow := result.EngineEvidence[report.EngineLoop], result.EngineEvidence[report.EngineWorkflow]

	if result.MatchedExposure != 3 || loop.Day14Escapes != 1 || workflow.Day14Escapes != 0 ||
		loop.Calibration != (report.Calibration{Observed: 2, Agreed: 1}) ||
		workflow.Calibration != (report.Calibration{Observed: 1, Agreed: 1}) {
		t.Fatalf("exposure and outcomes = %d, %+v, %+v", result.MatchedExposure, loop, workflow)
	}

	wantLoopTrend := map[string]report.Guards{
		"2026-01-01": {Checked: 2, Blocked: 1},
		"2026-01-02": {Checked: 1, Blocked: 1},
	}
	wantWorkflowTrend := map[string]report.Guards{"2026-01-01": {Checked: 1, Blocked: 0}}

	if !reflect.DeepEqual(loop.GuardTrend, wantLoopTrend) ||
		!reflect.DeepEqual(workflow.GuardTrend, wantWorkflowTrend) ||
		result.Unknowns.Counts["day14_outcome"] != 3 ||
		result.Unknowns.Counts["guard_observation"] != 2 ||
		result.Unknowns.Counts["missing_exposure"] != 4 {
		t.Fatalf("trends and unknowns = %+v / %+v / %+v", loop.GuardTrend, workflow.GuardTrend, result.Unknowns)
	}

	wantMismatch := report.Discrepancy{
		Kind:   "day14_outcome_mismatch",
		Key:    "a01",
		Detail: "loop=escaped workflow=clear",
	}
	if !slices.Contains(result.Discrepancies, wantMismatch) {
		t.Fatalf("missing day-14 mismatch in %+v", result.Discrepancies)
	}
}

func TestDedupSameInstantAcrossOffsets(t *testing.T) {
	t.Parallel()

	extract, err := report.DecodeExtract([]byte(`{"version":1,"runs":[` +
		`{"runId":"r","engine":"loop","terminalAt":"2026-01-14T08:00:00Z"},` +
		`{"runId":"r","engine":"loop","terminalAt":"2026-01-14T10:00:00+02:00"}]}`))
	if err != nil {
		t.Fatalf("DecodeExtract: %v", err)
	}

	events, err := report.DecodeEvents([]byte(`[` +
		`{"eventId":"e","engine":"loop","mergedAt":"2026-01-14T08:00:00Z"},` +
		`{"eventId":"e","engine":"loop","mergedAt":"2026-01-14T10:00:00+02:00"}]`))
	if err != nil {
		t.Fatalf("DecodeEvents: %v", err)
	}

	got := report.Compare(extract, events).Dedup
	want := report.DedupSummary{DuplicateWorkflows: 0, DuplicateRuns: 1, DuplicateEvents: 1, ConflictingIDs: 0}

	if got != want {
		t.Errorf("dedup = %+v, want %+v", got, want)
	}
}

func TestUnsupportedVersion(t *testing.T) {
	t.Parallel()

	_, err := report.DecodeExtract([]byte(`{"version": 99}`))
	if !errors.Is(err, report.ErrUnsupportedVersion) {
		t.Fatalf("err = %v, want ErrUnsupportedVersion", err)
	}
}

func TestReplayProperty(t *testing.T) {
	t.Parallel()

	var noFollowUp report.FollowUp

	var noMerge report.MergeKey

	rapid.Check(t, func(draw *rapid.T) {
		hasLoop := rapid.Bool().Draw(draw, "hasLoop")
		hasWorkflow := rapid.Bool().Draw(draw, "hasWorkflow")
		hasEvent := rapid.Bool().Draw(draw, "hasEvent")
		extract := report.Extract{
			AsOf: time.Time{}, Workflows: nil, Runs: nil, Version: report.SupportedVersion,
			Admissions: []report.Admission{{
				ID: "a", LoopRunID: "r", WorkflowID: "w", EventID: "e", LoopPassed: true, WorkflowPassed: true,
				FollowUp: noFollowUp,
			}},
		}

		if hasLoop {
			run := report.Run{RunID: "r", Engine: report.EngineLoop, TerminalAt: time.Time{}}
			extract.Runs = []report.Run{run, run}
		}

		if hasWorkflow {
			extract.Workflows = []report.Workflow{{WorkflowID: "w", Engine: report.EngineWorkflow}}
		}

		var events []report.Event
		if hasEvent {
			events = []report.Event{{EventID: "e", Engine: report.EngineLoop, MergeKey: noMerge, MergedAt: time.Time{}}}
		}

		first, second := report.Compare(extract, events), report.Compare(extract, events)
		linked := hasLoop && hasWorkflow && hasEvent

		if !reflect.DeepEqual(first, second) || (linked && first.Admissions.JointPasses != 1) ||
			(!linked && first.Admissions.WithheldCredit != 1) {
			draw.Fatalf("unexpected replay=%+v linked=%v", first.Admissions, linked)
		}
	})
}

func FuzzDecode(f *testing.F) {
	f.Add([]byte(`{"version":1,"workflows":[],"runs":[]}`))
	f.Add([]byte(`[{"eventId":"e1","engine":"loop"}]`))

	f.Fuzz(func(_ *testing.T, data []byte) {
		extract, err := report.DecodeExtract(data)
		if err == nil {
			_ = report.Compare(extract, nil)
		}

		events, err := report.DecodeEvents(data)
		if err == nil {
			empty := report.Extract{
				AsOf: time.Time{}, Workflows: nil, Runs: nil, Admissions: nil, Version: report.SupportedVersion,
			}
			_ = report.Compare(empty, events)
		}
	})
}
