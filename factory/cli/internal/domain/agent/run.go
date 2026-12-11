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
	// ExitTimeout is the wrapper's own conversion of a harness wait timeout.
	ExitTimeout = 124
)

// Producers name the step that set a run's exit code.
const (
	ProducerHarness = "harness"
	ProducerWrapper = "wrapper"
	ProducerGate    = "gate"
)

// Values of the `pr` record that are not a pull request number.
const (
	PRNone    = "none"
	PRUnknown = "unknown"
)

// Modes a request may ask for; a request that names none gets ModeACP.
const (
	ModeACP      = "acp"
	ModeHeadless = "headless"
)

// Phase values a run writes as it moves through setup.
const (
	PhaseCheck     = "check"
	PhaseWorkspace = "workspace"
	PhaseShims     = "shims"
	PhaseBrief     = "brief"
	PhaseEnded     = "ended"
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
	errMode        = errors.New("mode is not supported")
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

// Published is what rescue left of a run's work: the branch it pushed, if any,
// and the result line that says why there is none or what was done.
type Published struct {
	Branch string
	Result string
}

// Rescue publishes a run's work after its harness ends.
type Rescue interface {
	Publish(ctx context.Context, code int) (Published, error)
}

// PullRequests finds the pull request for a branch. The number is empty when the branch has none.
type PullRequests interface {
	PullRequest(ctx context.Context, branch string) (string, error)
}

// Run carries one run. A nil Harness means no runner is attached.
type Run struct {
	Records Records
	Host    Admission
	Setup   Machine
	Harness Harness
	Rescue  Rescue
	Pulls   PullRequests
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
		return r.end(ExitRefused, ProducerGate, refusal(err))
	}

	err = r.Records.Write("mode", mode)
	if err != nil {
		return r.end(ExitSetup, ProducerWrapper, fmt.Errorf("write mode: %w", err))
	}

	return r.admitted(ctx)
}

func (r Run) started() bool {
	return r.Records.Exists("exit_code") || r.Records.Exists("pgid")
}

// intake returns the request's mode. It refuses the requests that need wrapper
// writes this port does not make.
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

	mode, ok := req["mode"].(string)
	if !ok || mode == "" {
		return ModeACP, nil
	}

	if mode != ModeACP && mode != ModeHeadless {
		return "", errMode
	}

	return mode, nil
}

func refusal(err error) error { return fmt.Errorf("run refused: %w", err) }

func (r Run) admitted(ctx context.Context) (int, error) {
	// A failed sweep is logged and never stops a launch.
	if r.Host.Sweep(ctx) != nil {
		err := r.Records.Write("log", "sweep: failed; the launch goes on\n")
		if err != nil {
			return r.end(ExitSetup, ProducerWrapper, fmt.Errorf("write log: %w", err))
		}
	}

	release, err := r.Host.Reserve()
	if err != nil {
		code := ExitSlotFull
		if errors.Is(err, ErrReviewReserve) {
			code = ExitReviewReserve
		}

		return r.end(code, ProducerGate, refusal(err))
	}

	defer release()

	code, err := r.setup(ctx)
	if err != nil {
		return r.end(code, ProducerWrapper, err)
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
		return r.rescued(ctx, ExitNoHarness, ProducerWrapper, errNoHarness)
	}

	code, err := r.Harness.Run(ctx)
	if err != nil {
		return r.rescued(ctx, ExitSetup, ProducerWrapper, err)
	}

	switch code {
	case 0:
		return r.rescued(ctx, 0, ProducerHarness, nil)
	case ExitTimeout:
		return r.rescued(ctx, code, ProducerWrapper, fmt.Errorf("%w: %d", errHarness, code))
	}

	return r.rescued(ctx, code, ProducerHarness, fmt.Errorf("%w: %d", errHarness, code))
}

// rescued publishes the run's work and records where it is, then writes the end,
// so a reader that sees the end sees the work.
func (r Run) rescued(ctx context.Context, code int, producer string, cause error) (int, error) {
	published, err := r.Rescue.Publish(ctx, code)
	if err != nil {
		err = r.Records.Write("log", "fault publication failed\n")
	} else {
		err = r.recordPublished(ctx, published)
	}

	if err != nil {
		cause = errors.Join(cause, fmt.Errorf("record publication: %w", err))
	}

	return r.end(code, producer, cause)
}

// recordPublished writes the publication result, and with a branch, the branch
// and its pull request: a number, "none" for no pull request, or "unknown" when
// the lookup failed.
func (r Run) recordPublished(ctx context.Context, published Published) error {
	err := r.put("publication", published.Result)
	if err != nil || published.Branch == "" {
		return err
	}

	err = r.put("branch", published.Branch)
	if err != nil {
		return err
	}

	number, lookupErr := r.Pulls.PullRequest(ctx, published.Branch)

	switch {
	case lookupErr != nil:
		number = PRUnknown
	case number == "":
		number = PRNone
	}

	return r.put("pr", number)
}

func (r Run) put(name, text string) error {
	err := r.Records.Write(name, text)
	if err != nil {
		return fmt.Errorf("write %s: %w", name, err)
	}

	return nil
}

func (r Run) phase(name string) error {
	err := r.Records.Write("phase", name)
	if err != nil {
		return fmt.Errorf("write phase: %w", err)
	}

	return nil
}

// end writes the log line, then the phase, producer and exit code, so a reader of the code finds the rest.
func (r Run) end(code int, producer string, cause error) (int, error) {
	var logErr error
	if cause != nil {
		logErr = r.Records.Write("log", cause.Error()+"\n")
	}

	err := errors.Join(
		logErr,
		r.Records.Write("phase", PhaseEnded),
		r.Records.Write("exit_producer", producer),
		r.Records.Write("exit_code", fmt.Sprintf("%d\n", code)),
	)
	if err != nil {
		return ExitSetup, fmt.Errorf("write end record: %w", err)
	}

	return code, cause
}
