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

// PhaseEnded is the phase of a run whose work rescue has already looked at.
const PhaseEnded = "ended"

// Producers say which step set a run's exit code.
const (
	ProducerGate    = "gate"
	ProducerWrapper = "wrapper"
	ProducerHarness = "harness"
)

// Modes say how a run drives its harness.
const (
	ModeACP      = "acp"
	ModeHeadless = "headless"
)

// The pull request of an Outcome is a number from 1, or one of these.
const (
	PRNone    = 0
	PRUnknown = -1
)

const reviewProfile = "review"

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
	errMode        = errors.New("mode is not acp or headless")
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

// Outcome is where a run's work is. A PR of PRUnknown means the lookup failed.
type Outcome struct {
	Branch      string
	Publication string
	PR          int
}

// Rescuer publishes the work a run left behind and reports where it went.
type Rescuer interface {
	Rescue(ctx context.Context, code int) (Outcome, error)
}

// Run carries one run. A nil Harness means no runner is attached.
type Run struct {
	Records Records
	Host    Admission
	Setup   Machine
	Rescue  Rescuer
	Harness Harness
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
		return r.end(ExitRefused, refusal(err), ProducerGate)
	}

	err = r.Records.Write("mode", mode+"\n")
	if err != nil {
		return r.end(ExitSetup, fmt.Errorf("write mode: %w", err), ProducerWrapper)
	}

	return r.admitted(ctx)
}

func (r Run) started() bool {
	return r.Records.Exists("exit_code") || r.Records.Exists("pgid")
}

// intake refuses the requests that need wrapper writes this port does not make,
// and returns the mode of the run, which is ACP unless the request says headless.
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

	switch req["mode"] {
	case nil, ModeACP:
		return ModeACP, nil
	case ModeHeadless:
		return ModeHeadless, nil
	}

	return "", errMode
}

func refusal(err error) error { return fmt.Errorf("run refused: %w", err) }

func (r Run) admitted(ctx context.Context) (int, error) {
	// A failed sweep is logged and never stops a launch.
	if r.Host.Sweep(ctx) != nil {
		err := r.Records.Write("log", "sweep: failed; the launch goes on\n")
		if err != nil {
			return r.end(ExitSetup, fmt.Errorf("write log: %w", err), ProducerWrapper)
		}
	}

	release, err := r.Host.Reserve()
	if err != nil {
		code := ExitSlotFull
		if errors.Is(err, ErrReviewReserve) {
			code = ExitReviewReserve
		}

		return r.end(code, refusal(err), ProducerGate)
	}

	defer release()

	code, err := r.setup(ctx)
	if err != nil {
		return r.finish(ctx, code, err, ProducerWrapper)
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
		return r.finish(ctx, ExitNoHarness, errNoHarness, ProducerWrapper)
	}

	code, err := r.Harness.Run(ctx)
	if err != nil {
		return r.finish(ctx, ExitSetup, err, ProducerWrapper)
	}

	if code != 0 {
		return r.finish(ctx, code, fmt.Errorf("%w: %d", errHarness, code), ProducerHarness)
	}

	return r.finish(ctx, 0, nil, ProducerHarness)
}

func (r Run) phase(name string) error {
	err := r.Records.Write("phase", name)
	if err != nil {
		return fmt.Errorf("write phase: %w", err)
	}

	return nil
}

// finish rescues the run's work, then writes the end, so a reader that sees the end sees the work.
func (r Run) finish(ctx context.Context, code int, cause error, producer string) (int, error) {
	err := r.rescue(ctx, code)
	if err == nil {
		err = r.phase(PhaseEnded)
	}

	if err != nil {
		return r.end(ExitSetup, err, ProducerWrapper)
	}

	return r.end(code, cause, producer)
}

// rescue writes the branch, pull request and publication records. A pull request
// is only recorded for a branch, and a failed rescue is logged, never fatal.
func (r Run) rescue(ctx context.Context, code int) error {
	out, err := r.Rescue.Rescue(ctx, code)
	if err != nil {
		return r.Records.Write("log", "fault publication failed\n")
	}

	pr := ""

	switch {
	case out.Branch == "":
	case out.PR == PRNone:
		pr = "none"
	case out.PR == PRUnknown:
		pr = "unknown"
	default:
		pr = strconv.Itoa(out.PR)
	}

	var errs []error

	for _, field := range [][2]string{{"branch", out.Branch}, {"pr", pr}, {"publication", out.Publication}} {
		if field[1] != "" {
			errs = append(errs, r.Records.Write(field[0], field[1]))
		}
	}

	return errors.Join(errs...)
}

// end writes the log line, then the producer and the exit code, so a reader of the code finds the reason.
func (r Run) end(code int, cause error, producer string) (int, error) {
	var logErr error
	if cause != nil {
		logErr = r.Records.Write("log", cause.Error()+"\n")
	}

	err := errors.Join(
		logErr,
		r.Records.Write("exit_producer", producer),
		r.Records.Write("exit_code", fmt.Sprintf("%d\n", code)),
	)
	if err != nil {
		return ExitSetup, fmt.Errorf("write end record: %w", err)
	}

	return code, cause
}
