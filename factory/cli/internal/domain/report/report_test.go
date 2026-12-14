// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package report_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"reflect"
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
	wantUnknowns   = 5
)

func buildFixture() (report.Extract, []report.Event) {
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
		events = append(events, report.Event{EventID: evtID, Engine: report.EngineLoop})
		adms = append(adms, report.Admission{
			ID: fmt.Sprintf("a%02d", idx), LoopRunID: runID, WorkflowID: wfID, EventID: evtID,
			LoopPassed: true, WorkflowPassed: idx <= wantJoint,
		})
	}

	workflows = append(workflows, workflows[0],
		report.Workflow{WorkflowID: "wc", Engine: report.EngineWorkflow},
		report.Workflow{WorkflowID: "wc", Engine: report.EngineLoop})
	runs, events = append(runs, runs[0]), append(events, events[0])

	for _, adm := range [][4]string{{"a08", "x", "w1", "e1"}, {"a09", "r1", "x", "e1"}, {"a10", "r1", "w1", "x"}} {
		adms = append(adms, report.Admission{
			ID: adm[0], LoopRunID: adm[1], WorkflowID: adm[2], EventID: adm[3], LoopPassed: true, WorkflowPassed: true,
		})
	}

	return report.Extract{Workflows: workflows, Runs: runs, Admissions: adms, Version: report.SupportedVersion}, events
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

func TestUnsupportedVersion(t *testing.T) {
	t.Parallel()

	_, err := report.DecodeExtract([]byte(`{"version": 99}`))
	if !errors.Is(err, report.ErrUnsupportedVersion) {
		t.Fatalf("err = %v, want ErrUnsupportedVersion", err)
	}
}

func TestReplayProperty(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(draw *rapid.T) {
		hasLoop := rapid.Bool().Draw(draw, "hasLoop")
		hasWorkflow := rapid.Bool().Draw(draw, "hasWorkflow")
		hasEvent := rapid.Bool().Draw(draw, "hasEvent")
		extract := report.Extract{
			Workflows: nil, Runs: nil, Version: report.SupportedVersion,
			Admissions: []report.Admission{{
				ID: "a", LoopRunID: "r", WorkflowID: "w", EventID: "e", LoopPassed: true, WorkflowPassed: true,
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
			events = []report.Event{{EventID: "e", Engine: report.EngineLoop}}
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
			empty := report.Extract{Workflows: nil, Runs: nil, Admissions: nil, Version: report.SupportedVersion}
			_ = report.Compare(empty, events)
		}
	})
}
