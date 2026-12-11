// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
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
)

// request is the part of a run request that intake reads.
type request struct {
	Profile  string `json:"profile"`
	StartRef string `json:"start_ref"` //nolint:tagliatelle // the request file is snake_case
}

// Records is a run's own record files, keyed by suffix.
type Records interface {
	Exists(name string) bool
	Write(name, text string) error
}

// Host holds the steps that touch the machine the run is on.
type Host interface {
	Claim() error
	Lock() (func(), error)
	Sweep(ctx context.Context) error
	Reserve() (func(), error)
	Check(ctx context.Context) error
	Workspace(ctx context.Context) error
	NeedsShims() bool
	BuildShims(ctx context.Context) error
}

// Harness runs the agent and returns its exit code.
type Harness interface {
	Run(ctx context.Context) (int, error)
}

// Run carries one run. A nil Harness means no runner is attached.
type Run struct {
	Records Records
	Host    Host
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

	err = intake(raw)
	if err != nil {
		return r.end(ExitRefused, refusal(err))
	}

	return r.admitted(ctx)
}

func (r Run) started() bool {
	return r.Records.Exists("exit_code") || r.Records.Exists("pgid")
}

// intake refuses the requests that need wrapper writes this port does not make.
func intake(raw []byte) error {
	var req request

	err := json.Unmarshal(raw, &req)
	if err != nil {
		return fmt.Errorf("read request: %w", err)
	}

	if req.Profile == reviewProfile {
		return errReviewShape
	}

	if req.StartRef != "" {
		return errStartRef
	}

	return nil
}

func refusal(err error) error { return fmt.Errorf("run refused: %w", err) }

func (r Run) admitted(ctx context.Context) (int, error) {
	// A failed sweep is logged and never stops a launch.
	if r.Host.Sweep(ctx) != nil {
		err := r.Records.Write("log", "sweep: failed; the launch goes on\n")
		if err != nil {
			return r.end(ExitSetup, fmt.Errorf("write log: %w", err))
		}
	}

	release, err := r.Host.Reserve()
	if err != nil {
		code := ExitSlotFull
		if errors.Is(err, ErrReviewReserve) {
			code = ExitReviewReserve
		}

		return r.end(code, refusal(err))
	}

	defer release()

	code, err := r.setup(ctx)
	if err != nil {
		return r.end(code, err)
	}

	return r.harness(ctx)
}

func (r Run) setup(ctx context.Context) (int, error) {
	steps := []struct {
		do    func(context.Context) error
		phase string
	}{
		{r.Host.Check, PhaseCheck},
		{r.Host.Workspace, PhaseWorkspace},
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
	if r.Host.NeedsShims() {
		err := r.phase(PhaseShims)
		if err == nil {
			err = r.Host.BuildShims(ctx)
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
		return r.end(ExitNoHarness, errNoHarness)
	}

	code, err := r.Harness.Run(ctx)
	if err != nil {
		return r.end(ExitSetup, err)
	}

	if code != 0 {
		return r.end(code, fmt.Errorf("%w: %d", errHarness, code))
	}

	return r.end(0, nil)
}

func (r Run) phase(name string) error {
	err := r.Records.Write("phase", name)
	if err != nil {
		return fmt.Errorf("write phase: %w", err)
	}

	return nil
}

// end writes the log line, then the exit code, so a reader of the code finds the reason.
func (r Run) end(code int, cause error) (int, error) {
	var logErr error
	if cause != nil {
		logErr = r.Records.Write("log", cause.Error()+"\n")
	}

	err := errors.Join(logErr, r.Records.Write("exit_code", fmt.Sprintf("%d\n", code)))
	if err != nil {
		return ExitSetup, fmt.Errorf("write end record: %w", err)
	}

	return code, cause
}
