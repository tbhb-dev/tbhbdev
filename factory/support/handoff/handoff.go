// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package handoff sends a job's files and a build to the first of several hosts that
// admits it, starts the job there over a remote link, and confirms that it began.
//
// # Production callers
//
// None.
//
// # Test callers
//
// factory/support/handoff.
//
// # Planned consumers
//
// The Go agent launch adapter that wires the handoff into run launch.
package handoff

import (
	"context"
	"errors"
	"fmt"
	"io"
	"slices"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/output"
)

// ExitRefused is the exit code of a launch that no host admitted or that the host refused.
const ExitRefused = 1

const (
	// exitUnreachable ends a launch whose ssh link failed, so the run may be live.
	exitUnreachable = 75
	remoteCollision = 73
	shimWindow      = 10 * time.Minute
	pollEvery       = 500 * time.Millisecond
)

// RemoteError reports that the host answered and its command exited nonzero.
// Code 65 is a digest mismatch and 73 is a run name another launch owns.
type RemoteError struct {
	Detail string
	Code   int
}

func (e *RemoteError) Error() string {
	return fmt.Sprintf("remote command failed (%d): %s", e.Code, e.Detail)
}

// Asset is a release build of the CLI for one OS and CPU.
type Asset struct {
	Name   string
	SHA256 string
	Bytes  []byte
}

// Files are the inputs a launch sends besides the build. A nil Schema is not sent.
type Files struct {
	Request []byte
	Prompt  []byte
	Schema  []byte
	Scan    []byte
}

// Reading is what the host reports of a run.
type Reading struct {
	Phase    string
	Text     string
	ExitCode int
	Exited   bool
	Launched bool
}

// Host is a machine a launch can be placed on.
type Host interface {
	Target() Target
}

// Target names a host for the lines a launch prints, and the build it needs.
type Target struct {
	Name    string
	Account string
	OS      string
	Arch    string
}

// Remote is the launching side of a host's run commands. A call that the host answers
// with a nonzero exit returns a *RemoteError; any other error means the ssh link failed.
type Remote[H Host] interface {
	Send(ctx context.Context, host H, name string, files Files, build Asset) error
	Start(ctx context.Context, host H, name string) error
	Read(ctx context.Context, host H, name string) (Reading, error)
	Owned(ctx context.Context, host H, name string) error
	// End gives up a run: it cleans the leftovers of one that a refusal ended before the
	// harness started, or else kills one that may be live.
	End(ctx context.Context, host H, name string, clean bool) error
}

// Launch is one request to place a run. Candidates are tried in order and the first
// to admit gets the run.
type Launch[H Host] struct {
	// Admit judges one candidate. It returns a warning to print, or an error that refuses the host.
	Admit func(ctx context.Context, host H) (string, error)
	// Build returns the release build for the admitted host.
	Build  func(host H) (Asset, error)
	Remote Remote[H]
	Now    func() time.Time
	Sleep  func(ctx context.Context, wait time.Duration) error
	Out    io.Writer
	Err    io.Writer
	// SlowPhase is the phase whose reading gets a longer window before the deadline.
	SlowPhase string
	// HarnessCodes are exit codes that, once the run has launched, are its own and read as ExitRefused.
	HarnessCodes []int
	Deadline     time.Time
	Name         string
	Candidates   []H
}

// Execute sends the run to the first host that admits it, starts it, and confirms the start.
// It prints the outcome and returns the caller's exit code.
func (l Launch[H]) Execute(ctx context.Context, files Files) int {
	admitted, ok := l.admit(ctx)
	if !ok {
		return ExitRefused
	}

	host := l.Candidates[admitted]

	// The build is chosen after admission, so a replaced host gets its own.
	build, err := l.Build(host)
	if err != nil {
		target := host.Target()

		output.Linef(l.Err, "%s: no release build for %s/%s: %v", l.Name, target.OS, target.Arch, err)

		return ExitRefused
	}

	// Both ssh calls stop at the startup deadline.
	bound, cancel := l.within(ctx, l.Deadline)

	err = l.Remote.Send(bound, host, l.Name, files, build)
	if err == nil {
		err = l.Remote.Start(bound, host, l.Name)
	}

	cancel()

	if err != nil {
		return l.startFailed(ctx, host, err)
	}

	return l.poll(ctx, host)
}

// within bounds an ssh call by the time left before limit. An overdue limit gives a
// context that is already done, so the call fails without waiting on the host.
func (l Launch[H]) within(ctx context.Context, limit time.Time) (context.Context, context.CancelFunc) {
	return context.WithTimeout(ctx, max(limit.Sub(l.Now()), 0))
}

// admit returns the index of the first candidate that admits the run.
func (l Launch[H]) admit(ctx context.Context) (int, bool) {
	var last error

	for idx, host := range l.Candidates {
		warning, err := l.Admit(ctx, host)
		if err == nil {
			if warning != "" {
				output.Linef(l.Err, "%s", warning)
			}

			return idx, true
		}

		last = err
	}

	output.Linef(l.Err, "%v", last)

	return 0, false
}

func isCode(err error, code int) bool {
	failure, ok := errors.AsType[*RemoteError](err)

	return ok && failure.Code == code
}

// startFailed reports a failed send or start. A refused or taken name is the caller's 1;
// a lost link leaves the run possibly live, so its owner claim stays and the code is 75.
func (l Launch[H]) startFailed(ctx context.Context, host H, err error) int {
	if !isCode(err, remoteCollision) && isCode(l.Remote.Owned(ctx, host, l.Name), remoteCollision) {
		output.Linef(l.Err, "%s: not the owner of this run", l.Name)

		return ExitRefused
	}

	if _, remote := errors.AsType[*RemoteError](err); remote {
		output.Linef(l.Out, "%s: launch failed host=%s phase=remote-failed\n%v", l.Name, host.Target().Name, err)

		return ExitRefused
	}

	output.Linef(l.Out, "%s: launch unconfirmed host=%s phase=unreachable", l.Name, host.Target().Name)

	return exitUnreachable
}

func (l Launch[H]) poll(ctx context.Context, host H) int {
	limit := l.Deadline

	for {
		bound, cancel := l.within(ctx, limit)
		reading, err := l.Remote.Read(bound, host, l.Name)

		cancel()

		if err != nil {
			return l.unconfirmed(ctx, host, "unreachable")
		}

		limit = l.Deadline
		if l.SlowPhase != "" && reading.Phase == l.SlowPhase {
			limit = limit.Add(shimWindow)
		}

		switch {
		case reading.Exited:
			return l.finish(ctx, host, reading)
		case reading.Launched:
			target := host.Target()

			output.Linef(l.Out, "%s: launched host=%s account=%s", l.Name, target.Name, target.Account)

			return 0
		case !l.Now().Before(limit):
			return l.unconfirmed(ctx, host, reading.Phase)
		}

		if l.Sleep(ctx, pollEvery) != nil {
			return ExitRefused
		}
	}
}

// finish prints a run that ended during startup. A refusal before the harness started
// frees the name; the same codes after it are the harness's own and read as 1.
func (l Launch[H]) finish(ctx context.Context, host H, reading Reading) int {
	output.Linef(l.Out, "%s: exit_code=%d\n%s", l.Name, reading.ExitCode, reading.Text)

	if reading.ExitCode != 0 && !reading.Launched {
		err := l.Remote.End(ctx, host, l.Name, true)
		if err != nil {
			output.Linef(l.Err, "%s: clean failed: %v", l.Name, err)
		}
	}

	if reading.Launched && slices.Contains(l.HarnessCodes, reading.ExitCode) {
		return ExitRefused
	}

	return reading.ExitCode
}

// unconfirmed kills a run whose start was not seen by the deadline.
func (l Launch[H]) unconfirmed(ctx context.Context, host H, phase string) int {
	output.Linef(l.Out, "%s: launch unconfirmed host=%s phase=%s", l.Name, host.Target().Name, phase)

	err := l.Remote.End(ctx, host, l.Name, false)
	if err != nil {
		output.Linef(l.Err, "%s: kill failed: %v", l.Name, err)
	}

	return ExitRefused
}
