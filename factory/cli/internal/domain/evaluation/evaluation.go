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
	// ErrMismatch reports an export whose frozen digest, links, or verdicts do not reproduce.
	ErrMismatch = errors.New("evaluation export does not reproduce")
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

// Verdict is the prescribed judgment of one run: the mean of its raw judge repeats passes
// when it is no more than the calibration threshold below the reference score.
type Verdict struct {
	AssignmentID string  `json:"assignmentId"`
	RunID        string  `json:"runId"`
	MeanScore    float64 `json:"meanScore"`
	Passed       bool    `json:"passed"`
}

// State holds the frozen evaluation plan and durable run/repeat/verdict history.
type State struct {
	Runs         []Run         `json:"runs"`
	JudgeRepeats []JudgeRepeat `json:"judgeRepeats"`
	Verdicts     []Verdict     `json:"verdicts"`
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
	s.Runs = []Run{}
	s.JudgeRepeats = []JudgeRepeat{}
	s.Verdicts = []Verdict{}

	return nil
}

// RecordRun appends a run attempt linked to a frozen assignment and assigns its attempt number.
func (s *State) RecordRun(run Run) (Run, error) {
	err := s.requireValidState()
	if err != nil {
		return Run{}, err
	}

	_, err = s.requireFrozenAssignment(run.AssignmentID)
	if err != nil {
		return Run{}, err
	}

	if !validRun(run) {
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
	err := s.requireValidState()
	if err != nil {
		return err
	}

	assignment, err := s.requireFrozenAssignment(rep.AssignmentID)
	if err != nil {
		return err
	}

	rIdx := runIndex(s.Runs, rep.RunID, rep.AssignmentID)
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

// Judge computes and records the verdict of a completed run once all its calibrated repeats exist.
func (s *State) Judge(runID string) (Verdict, error) {
	err := s.requireValidState()
	if err != nil {
		return Verdict{}, err
	}

	rIdx := slices.IndexFunc(s.Runs, func(run Run) bool { return run.RunID == runID })
	if rIdx < 0 {
		return Verdict{}, fmt.Errorf("%w: %q", ErrUnknownRun, runID)
	}

	if slices.ContainsFunc(s.Verdicts, func(prev Verdict) bool { return prev.RunID == runID }) {
		return Verdict{}, fmt.Errorf("%w: run %q already judged", ErrInvalid, runID)
	}

	verdict, ok := verdictFor(s.Runs[rIdx], s.JudgeRepeats, s.Frozen.Calibration)
	if !ok {
		return Verdict{}, fmt.Errorf("%w: run %q lacks %d completed judge repeats", ErrInvalid, runID,
			s.Frozen.Calibration.Repeats)
	}

	s.Verdicts = append(s.Verdicts, verdict)

	return verdict, nil
}

// Export returns the durable evidence: frozen manifest, runs, retries, repeats, and verdicts.
func (s *State) Export() ([]byte, error) {
	err := s.requireValidState()
	if err != nil {
		return nil, err
	}

	out := *s
	if out.Runs == nil {
		out.Runs = []Run{}
	}

	if out.JudgeRepeats == nil {
		out.JudgeRepeats = []JudgeRepeat{}
	}

	if out.Verdicts == nil {
		out.Verdicts = []Verdict{}
	}

	raw, err := json.MarshalIndent(out, "", "  ")
	if err != nil {
		return nil, fmt.Errorf("marshal evaluation export: %w", err)
	}

	return raw, nil
}

// Rerun re-derives every recorded verdict from an export and fails with ErrMismatch when the
// frozen digest, assignment links, or any verdict does not reproduce.
func Rerun(raw []byte) ([]Verdict, error) {
	var state State

	err := json.Unmarshal(raw, &state)
	if err != nil {
		return nil, fmt.Errorf("%w: %w", ErrInvalid, err)
	}

	err = state.verifyLinks()
	if err != nil {
		return nil, err
	}

	return state.verifyVerdicts()
}

// Pending returns frozen assignments without a completed run, preserving unrun items and retries.
func (s *State) Pending() ([]Assignment, error) {
	err := s.requireValidState()
	if err != nil {
		return nil, err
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

func (s *State) requireValidState() error {
	if s.Frozen.Digest == "" {
		return ErrNotFrozen
	}

	err := s.verifyLinks()
	if err != nil {
		return err
	}

	_, err = s.verifyVerdicts()

	return err
}

func (s *State) verifyLinks() error {
	want, err := digestOf(s.Frozen)
	if err != nil || want != s.Frozen.Digest {
		return fmt.Errorf("%w: frozen digest", ErrMismatch)
	}

	rebuilt, err := buildFrozen(
		s.Frozen.SuiteID, s.Frozen.SuiteVersion, s.Frozen.Calibration, s.Frozen.Assignments, s.Frozen.FrozenAt,
	)
	if err != nil || rebuilt.Digest != s.Frozen.Digest {
		return fmt.Errorf("%w: frozen manifest", ErrMismatch)
	}

	err = s.verifyRuns()
	if err != nil {
		return err
	}

	return s.verifyRepeats()
}

func (s *State) verifyRuns() error {
	seen := make(map[string]bool, len(s.Runs))
	attempts := make(map[string]int, len(s.Frozen.Assignments))

	for _, run := range s.Runs {
		_, err := s.requireFrozenAssignment(run.AssignmentID)
		if err != nil {
			return fmt.Errorf("%w: run %q: %w", ErrMismatch, run.RunID, err)
		}

		if !validRun(run) || seen[run.RunID] || run.Attempt != attempts[run.AssignmentID]+1 {
			return fmt.Errorf("%w: run %q", ErrMismatch, run.RunID)
		}

		seen[run.RunID] = true
		attempts[run.AssignmentID]++
	}

	return nil
}

func (s *State) verifyVerdicts() ([]Verdict, error) {
	seen := make(map[string]bool, len(s.Verdicts))
	verdicts := make([]Verdict, 0, len(s.Verdicts))

	for _, recorded := range s.Verdicts {
		if seen[recorded.RunID] {
			return nil, fmt.Errorf("%w: duplicate verdict for run %q", ErrMismatch, recorded.RunID)
		}

		rIdx := runIndex(s.Runs, recorded.RunID, recorded.AssignmentID)
		if rIdx < 0 {
			return nil, fmt.Errorf("%w: verdict for unknown run %q", ErrMismatch, recorded.RunID)
		}

		got, ok := verdictFor(s.Runs[rIdx], s.JudgeRepeats, s.Frozen.Calibration)
		if !ok || got != recorded {
			return nil, fmt.Errorf("%w: verdict for run %q", ErrMismatch, recorded.RunID)
		}

		seen[recorded.RunID] = true

		verdicts = append(verdicts, got)
	}

	return verdicts, nil
}

func (s *State) verifyRepeats() error {
	type repeatKey struct {
		runID  string
		repeat int
	}

	seen := make(map[repeatKey]bool, len(s.JudgeRepeats))

	for _, rep := range s.JudgeRepeats {
		assignment, err := s.requireFrozenAssignment(rep.AssignmentID)
		if err != nil {
			return fmt.Errorf("%w: repeat for run %q: %w", ErrMismatch, rep.RunID, err)
		}

		rIdx := runIndex(s.Runs, rep.RunID, rep.AssignmentID)
		if rIdx < 0 {
			return fmt.Errorf("%w: repeat for run %q", ErrMismatch, rep.RunID)
		}

		err = validateRepeatData(s.Runs[rIdx], rep, assignment, s.Frozen.Calibration)
		if err != nil {
			return fmt.Errorf("%w: repeat for run %q: %w", ErrMismatch, rep.RunID, err)
		}

		key := repeatKey{runID: rep.RunID, repeat: rep.Repeat}
		if seen[key] {
			return fmt.Errorf("%w: duplicate repeat %d for run %q", ErrMismatch, rep.Repeat, rep.RunID)
		}

		seen[key] = true
	}

	return nil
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

func validRun(run Run) bool {
	return run.RunID != "" && slices.Contains([]RunStatus{RunCompleted, RunFailed, RunAborted}, run.Status)
}

func runIndex(runs []Run, runID, assignID string) int {
	return slices.IndexFunc(runs, func(run Run) bool {
		return run.RunID == runID && run.AssignmentID == assignID
	})
}

func verdictFor(run Run, repeats []JudgeRepeat, cal Calibration) (Verdict, bool) {
	var total float64

	count := 0

	for _, rep := range repeats {
		if rep.RunID == run.RunID && rep.AssignmentID == run.AssignmentID {
			total += rep.RawScore
			count++
		}
	}

	if run.Status != RunCompleted || count != cal.Repeats {
		return Verdict{AssignmentID: "", RunID: "", MeanScore: 0, Passed: false}, false
	}

	mean := total / float64(count)

	return Verdict{
		AssignmentID: run.AssignmentID, RunID: run.RunID, MeanScore: mean,
		Passed: mean >= cal.ReferenceScore-cal.Threshold,
	}, true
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

	var err error

	seen := make(map[string]bool, len(inputs))
	assigns := make([]Assignment, 0, len(inputs))

	for _, item := range inputs {
		if seen[item.ID] || (item.SuiteVersion != "" && item.SuiteVersion != suiteVer) || slices.Contains([]string{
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

	frozen.Digest, err = digestOf(frozen)
	if err != nil {
		return Frozen{}, err
	}

	return frozen, nil
}

// digestOf hashes the manifest with its Digest field blanked.
func digestOf(frozen Frozen) (string, error) {
	frozen.Digest = ""

	raw, err := json.Marshal(frozen)
	if err != nil {
		return "", fmt.Errorf("marshal frozen manifest: %w", err)
	}

	sum := sha256.Sum256(raw)

	return hex.EncodeToString(sum[:]), nil
}

func isFinite(val float64) bool { return !math.IsNaN(val) && !math.IsInf(val, 0) }
