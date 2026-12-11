// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
)

// Exit codes of a run that ends before or without its harness.
const (
	ExitRefused       = 1
	ExitSlotFull      = 200
	ExitReviewReserve = 201
	ExitNoHarness     = 202
	ExitSetup         = 203
)

// Phase values a run writes as it moves through setup.
const (
	PhaseCheck     = "check"
	PhaseWorkspace = "workspace"
	PhaseShims     = "shims"
	PhaseBrief     = "brief"
)

const reviewProfile = "review"

// Modes a run drives its harness in. The request names one; ACP is the default.
const (
	ModeACP      = "acp"
	ModeHeadless = "headless"
)

// Producers say who set a run's exit code.
const (
	producerHarness = "harness"
	producerWrapper = "wrapper"
	producerGate    = "gate"
)

// PR is the pull request a run's branch has: a number above zero, or one of the two words below.
type PR int

// PRNone means the branch has no pull request. PRUnknown means the lookup failed.
const (
	PRNone    PR = 0
	PRUnknown PR = -1
)

func (p PR) String() string {
	switch {
	case p > 0:
		return strconv.Itoa(int(p))
	case p == PRUnknown:
		return "unknown"
	default:
		return "none"
	}
}

// Published says where a run's work is. An empty Branch or Publication is left out of the record.
type Published struct {
	Branch      string
	Publication string
	PR          PR
}

var (
	// ErrSlotFull means no slot is free on the host.
	ErrSlotFull = errors.New("no agent slot available")
	// ErrReviewReserve means the last slots are kept for reviews.
	ErrReviewReserve = errors.New("slot reserved for reviews")

	errStarted     = errors.New("run has already started")
	errHarness     = errors.New("harness exited")
	errNoHarness   = errors.New("no harness runner is attached")
	errReviewShape = errors.New("review profile is not supported")
	errStartRef    = errors.New("start_ref is not supported")
	errMode        = errors.New("mode is not supported")

	errFaultPublication = errors.New("fault publication failed")
)

// Records is a run's own record files, keyed by suffix.
type Records interface {
	Exists(name string) bool
	Write(name, text string) error
}

// Admission holds the steps that let a run on to the machine it is on.
type Admission interface {
	Claim() error
	Lock() (func(), error)
	Sweep(ctx context.Context) error
	Reserve() (func(), error)
}

// Machine holds the setup steps that touch the machine the run is on.
type Machine interface {
	Check(ctx context.Context) error
	Workspace(ctx context.Context) error
	NeedsShims() bool
	BuildShims(ctx context.Context) error
}

// Harness runs the agent and returns its exit code.
type Harness interface {
	Run(ctx context.Context) (int, error)
}

// Rescuer publishes the work a run left and reports where it is.
// A failed lookup of the PR is reported as PRUnknown, not as an error.
type Rescuer interface {
	Rescue(ctx context.Context, code int) (Published, error)
}

// Run carries one run. A nil Harness means no runner is attached.
type Run struct {
	Records Records
	Host    Admission
	Setup   Machine
	Harness Harness
	Rescue  Rescuer
}

// Execute takes a run from intake to its end record and returns the exit code.
// The error is set exactly when the code is nonzero.
func (r Run) Execute(ctx context.Context, raw []byte) (int, error) {
	// Nothing before the lock is held, and nothing after a repeat start, may
	// write: the records belong to the earlier run.
	if r.started() {
		return ExitRefused, errStarted
	}

	err := r.Host.Claim()
	if err != nil {
		return ExitRefused, fmt.Errorf("claim run: %w", err)
	}

	unlock, err := r.Host.Lock()
	if err != nil {
		return ExitRefused, fmt.Errorf("lock run: %w", err)
	}

	defer unlock()

	if r.started() {
		return ExitRefused, errStarted
	}

	mode, err := intake(raw)
	if err != nil {
		return r.end(ExitRefused, producerWrapper, refusal(err))
	}

	err = r.Records.Write("mode", mode)
	if err != nil {
		return r.end(ExitSetup, producerWrapper, fmt.Errorf("write mode: %w", err))
	}

	return r.admitted(ctx)
}

func (r Run) started() bool {
	return r.Records.Exists("exit_code") || r.Records.Exists("pgid")
}

// intake refuses the requests that need wrapper writes this port does not make
// and returns the mode the request names.
func intake(raw []byte) (string, error) {
	var req map[string]any

	err := json.Unmarshal(raw, &req)
	if err != nil {
		return "", fmt.Errorf("read request: %w", err)
	}

	if req["profile"] == reviewProfile {
		return "", errReviewShape
	}

	if ref, ok := req["start_ref"].(string); ok && ref != "" {
		return "", errStartRef
	}

	mode := ModeACP

	if value, present := req["mode"]; present {
		named, isString := value.(string)
		if !isString || (named != ModeACP && named != ModeHeadless) {
			return "", errMode
		}

		mode = named
	}

	return mode, nil
}

func refusal(err error) error { return fmt.Errorf("run refused: %w", err) }

func (r Run) admitted(ctx context.Context) (int, error) {
	// A failed sweep is logged and never stops a launch.
	if r.Host.Sweep(ctx) != nil {
		err := r.Records.Write("log", "sweep: failed; the launch goes on\n")
		if err != nil {
			return r.end(ExitSetup, producerWrapper, fmt.Errorf("write log: %w", err))
		}
	}

	release, err := r.Host.Reserve()
	if err != nil {
		code := ExitSlotFull
		if errors.Is(err, ErrReviewReserve) {
			code = ExitReviewReserve
		}

		return r.end(code, producerGate, refusal(err))
	}

	defer release()

	code, err := r.setup(ctx)
	if err != nil {
		return r.conclude(ctx, code, producerWrapper, err)
	}

	return r.harness(ctx)
}

func (r Run) setup(ctx context.Context) (int, error) {
	steps := []struct {
		do    func(context.Context) error
		phase string
	}{
		{r.Setup.Check, PhaseCheck},
		{r.Setup.Workspace, PhaseWorkspace},
	}

	for _, step := range steps {
		err := r.phase(step.phase)
		if err == nil {
			err = step.do(ctx)
		}

		if err != nil {
			return ExitSetup, fmt.Errorf("%s: %w", step.phase, err)
		}
	}

	// The shims phase stays until launch, so brief is written only without it.
	if r.Setup.NeedsShims() {
		err := r.phase(PhaseShims)
		if err == nil {
			err = r.Setup.BuildShims(ctx)
		}

		if err != nil {
			return ExitSetup, fmt.Errorf("%s: %w", PhaseShims, err)
		}

		return 0, nil
	}

	err := r.phase(PhaseBrief)
	if err != nil {
		return ExitSetup, err
	}

	return 0, nil
}

func (r Run) harness(ctx context.Context) (int, error) {
	if r.Harness == nil {
		return r.conclude(ctx, ExitNoHarness, producerWrapper, errNoHarness)
	}

	code, err := r.Harness.Run(ctx)
	if err != nil {
		return r.conclude(ctx, ExitSetup, producerWrapper, err)
	}

	if code != 0 {
		return r.conclude(ctx, code, producerHarness, fmt.Errorf("%w: %d", errHarness, code))
	}

	return r.conclude(ctx, 0, producerHarness, nil)
}

func (r Run) phase(name string) error {
	err := r.Records.Write("phase", name)
	if err != nil {
		return fmt.Errorf("write phase: %w", err)
	}

	return nil
}

// conclude ends a run that got a slot. Rescue runs first, so a reader that sees the end sees the work.
func (r Run) conclude(ctx context.Context, code int, producer string, cause error) (int, error) {
	logErr := r.log(cause)

	published, rescueErr := r.Rescue.Rescue(ctx, code)
	if rescueErr != nil {
		logErr = errors.Join(logErr, r.log(errFaultPublication))
		published = Published{Branch: "", Publication: "", PR: PRUnknown}
	}

	files := []struct{ name, text string }{
		{"branch", published.Branch}, {"pr", published.PR.String()}, {"publication", published.Publication},
	}
	for _, file := range files {
		if file.text != "" {
			logErr = errors.Join(logErr, r.Records.Write(file.name, file.text))
		}
	}

	return r.finish(code, producer, cause, logErr)
}

// end writes the log line, then the end record.
func (r Run) end(code int, producer string, cause error) (int, error) {
	return r.finish(code, producer, cause, r.log(cause))
}

func (r Run) log(cause error) error {
	if cause == nil {
		return nil
	}

	err := r.Records.Write("log", cause.Error()+"\n")
	if err != nil {
		return fmt.Errorf("write log: %w", err)
	}

	return nil
}

// finish writes the phase, the producer, then the exit code, so a reader of the code finds the rest.
func (r Run) finish(code int, producer string, cause, written error) (int, error) {
	err := errors.Join(
		written,
		r.Records.Write("phase", "ended"),
		r.Records.Write("exit_producer", producer),
		r.Records.Write("exit_code", fmt.Sprintf("%d\n", code)),
	)
	if err != nil {
		return ExitSetup, fmt.Errorf("write end record: %w", err)
	}

	return code, cause
}
