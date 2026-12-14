// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package evaluation freezes evaluation plans and tracks assignment-linked run and repeat state.
package evaluation

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"slices"
	"time"
)

var (
	// ErrNotFrozen reports operations attempted before Freeze.
	ErrNotFrozen = errors.New("evaluation plan is not frozen")
	// ErrAlreadyFrozen reports a duplicate Freeze attempt.
	ErrAlreadyFrozen = errors.New("evaluation plan is already frozen")
	// ErrInvalid reports malformed plan, run, or repeat data.
	ErrInvalid = errors.New("invalid evaluation data")
	// ErrUnknownAssignment reports a run or repeat for an unfrozen assignment.
	ErrUnknownAssignment = errors.New("unknown evaluation assignment")
	// ErrUnknownRun reports a judge repeat for an unknown run.
	ErrUnknownRun = errors.New("unknown evaluation run")
)

// Calibration pins blinded judge repeats, reference baseline, and pass threshold.
type Calibration struct {
	JudgeID        string  `json:"judgeId"`
	JudgeVersion   string  `json:"judgeVersion"`
	RubricDigest   string  `json:"rubricDigest"`
	ReferenceID    string  `json:"referenceId"`
	ReferenceScore float64 `json:"referenceScore"`
	Threshold      float64 `json:"threshold"`
	Repeats        int     `json:"repeats"`
	Blinded        bool    `json:"blinded"`
}

// Assignment links a suite task and system into one frozen executable unit.
type Assignment struct {
	ID            string `json:"id"`
	TaskID        string `json:"taskId"`
	TaskVersion   string `json:"taskVersion"`
	SystemID      string `json:"systemId"`
	SystemVersion string `json:"systemVersion"`
	SuiteVersion  string `json:"suiteVersion"`
}

// Frozen is the immutable evaluation manifest captured before any run executes.
type Frozen struct {
	FrozenAt     time.Time    `json:"frozenAt"`
	SuiteID      string       `json:"suiteId"`
	SuiteVersion string       `json:"suiteVersion"`
	Digest       string       `json:"digest"`
	Assignments  []Assignment `json:"assignments"`
	Calibration  Calibration  `json:"calibration"`
}

// RunStatus records how a single execution attempt ended.
type RunStatus string

const (
	// RunCompleted indicates candidate execution succeeded.
	RunCompleted RunStatus = "completed"
	// RunFailed indicates execution failed and may retry.
	RunFailed RunStatus = "failed"
	// RunAborted indicates execution was interrupted (e.g. account reset) and may retry.
	RunAborted RunStatus = "aborted"
)

// Run links one execution attempt to a frozen assignment.
type Run struct {
	RunID        string    `json:"runId"`
	AssignmentID string    `json:"assignmentId"`
	Status       RunStatus `json:"status"`
	Attempt      int       `json:"attempt"`
}

// JudgeRepeat records one pinned blinded judge repeat score for a run.
type JudgeRepeat struct {
	AssignmentID string  `json:"assignmentId"`
	RunID        string  `json:"runId"`
	JudgeVersion string  `json:"judgeVersion"`
	BlindID      string  `json:"blindId"`
	RawScore     float64 `json:"rawScore"`
	Repeat       int     `json:"repeat"`
	Blinded      bool    `json:"blinded"`
}

// State holds the frozen evaluation plan and durable run/repeat history.
type State struct {
	Runs         []Run         `json:"runs"`
	JudgeRepeats []JudgeRepeat `json:"judgeRepeats"`
	Frozen       Frozen        `json:"frozen"`
}

// Freeze locks suite, task, system, assignment, and calibration versions before execution.
func (s *State) Freeze(suiteID, suiteVer string, cal Calibration, assigns []Assignment, at time.Time) error {
	if s.Frozen.Digest != "" {
		return ErrAlreadyFrozen
	}

	frozen, err := buildFrozen(suiteID, suiteVer, cal, assigns, at)
	if err != nil {
		return err
	}

	s.Frozen = frozen

	return nil
}

// RecordRun appends a run attempt linked to a frozen assignment and assigns its attempt number.
func (s *State) RecordRun(run Run) (Run, error) {
	_, err := s.requireFrozenAssignment(run.AssignmentID)
	if err != nil {
		return Run{}, err
	}

	if run.RunID == "" || !slices.Contains([]RunStatus{RunCompleted, RunFailed, RunAborted}, run.Status) {
		return Run{}, fmt.Errorf("%w: invalid run %q", ErrInvalid, run.RunID)
	}

	attempts := 0

	for _, prev := range s.Runs {
		if prev.RunID == run.RunID {
			return Run{}, fmt.Errorf("%w: duplicate runId %q", ErrInvalid, run.RunID)
		}

		if prev.AssignmentID == run.AssignmentID {
			attempts++
		}
	}

	run.Attempt = attempts + 1
	s.Runs = append(s.Runs, run)

	return run, nil
}

// RecordRepeat appends a pinned blinded judge repeat linked to an assignment and completed run.
func (s *State) RecordRepeat(rep JudgeRepeat) error {
	assignment, err := s.requireFrozenAssignment(rep.AssignmentID)
	if err != nil {
		return err
	}

	rIdx := slices.IndexFunc(s.Runs, func(run Run) bool {
		return run.RunID == rep.RunID && run.AssignmentID == rep.AssignmentID
	})
	if rIdx < 0 {
		return fmt.Errorf("%w: %q", ErrUnknownRun, rep.RunID)
	}

	err = validateRepeatData(s.Runs[rIdx], rep, assignment, s.Frozen.Calibration)
	if err != nil {
		return err
	}

	for _, prev := range s.JudgeRepeats {
		if prev.RunID == rep.RunID && prev.Repeat == rep.Repeat {
			return fmt.Errorf("%w: duplicate repeat %d", ErrInvalid, rep.Repeat)
		}
	}

	s.JudgeRepeats = append(s.JudgeRepeats, rep)

	return nil
}

// Pending returns frozen assignments without a completed run, preserving unrun items and retries.
func (s *State) Pending() ([]Assignment, error) {
	if s.Frozen.Digest == "" {
		return nil, ErrNotFrozen
	}

	var pending []Assignment

	for _, item := range s.Frozen.Assignments {
		if !slices.ContainsFunc(s.Runs, func(run Run) bool {
			return run.AssignmentID == item.ID && run.Status == RunCompleted
		}) {
			pending = append(pending, item)
		}
	}

	return pending, nil
}

func (s *State) requireFrozenAssignment(assignID string) (Assignment, error) {
	if s.Frozen.Digest == "" {
		return Assignment{}, ErrNotFrozen
	}

	for _, item := range s.Frozen.Assignments {
		if item.ID == assignID {
			return item, nil
		}
	}

	return Assignment{}, fmt.Errorf("%w: %q", ErrUnknownAssignment, assignID)
}

func validateRepeatData(run Run, rep JudgeRepeat, assignment Assignment, cal Calibration) error {
	if run.Status != RunCompleted || !rep.Blinded || rep.BlindID == "" ||
		rep.BlindID == assignment.SystemID || rep.JudgeVersion != cal.JudgeVersion ||
		rep.Repeat < 1 || rep.Repeat > cal.Repeats || !isFinite(rep.RawScore) {
		return fmt.Errorf("%w: invalid blinded judge repeat", ErrInvalid)
	}

	return nil
}

func buildFrozen(
	suiteID, suiteVer string, cal Calibration, inputs []Assignment, frozenAt time.Time,
) (Frozen, error) {
	if frozenAt.IsZero() || len(inputs) == 0 || !cal.Blinded || cal.Repeats < 1 ||
		!isFinite(cal.ReferenceScore) || !isFinite(cal.Threshold) ||
		slices.Contains([]string{
			suiteID, suiteVer, cal.JudgeID, cal.JudgeVersion, cal.RubricDigest, cal.ReferenceID,
		}, "") {
		return Frozen{}, fmt.Errorf("%w: invalid suite, calibration, or assignments", ErrInvalid)
	}

	seen := make(map[string]bool, len(inputs))
	assigns := make([]Assignment, 0, len(inputs))

	for _, item := range inputs {
		if seen[item.ID] || slices.Contains([]string{
			item.ID, item.TaskID, item.TaskVersion, item.SystemID, item.SystemVersion,
		}, "") {
			return Frozen{}, fmt.Errorf("%w: invalid assignment %q", ErrInvalid, item.ID)
		}

		seen[item.ID], item.SuiteVersion = true, suiteVer
		assigns = append(assigns, item)
	}

	frozen := Frozen{
		FrozenAt: frozenAt.UTC(), SuiteID: suiteID, SuiteVersion: suiteVer,
		Digest: "", Assignments: assigns, Calibration: cal,
	}

	raw, err := json.Marshal(frozen)
	if err != nil {
		return Frozen{}, fmt.Errorf("marshal frozen manifest: %w", err)
	}

	sum := sha256.Sum256(raw)
	frozen.Digest = hex.EncodeToString(sum[:])

	return frozen, nil
}

func isFinite(val float64) bool { return !math.IsNaN(val) && !math.IsInf(val, 0) }
