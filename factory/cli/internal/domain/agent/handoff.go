// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent

import (
	"context"
	"errors"
	"fmt"
	"io"
	"time"
)

// ExitUnreachable ends a launch whose ssh link failed, so the run may be live.
const ExitUnreachable = 75

const (
	remoteCollision = 73
	shimWindow      = 10 * time.Minute
	pollEvery       = 500 * time.Millisecond
)

// ErrLink means the ssh link failed before the host answered.
var ErrLink = errors.New("ssh link failed")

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

// Releases finds the release build for a CPU and OS.
type Releases interface {
	Asset(os OS, arch string) (Asset, error)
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

// Remote is the launching side of a host's run commands. A Send or Start that the host
// answers with a nonzero exit returns a *RemoteError, and one that loses the link, ErrLink.
type Remote interface {
	Send(ctx context.Context, host Host, name string, files Files, build Asset) error
	Start(ctx context.Context, host Host, name string) error
	Read(ctx context.Context, host Host, name string) (Reading, error)
	Owned(ctx context.Context, host Host, name string) error
	End(ctx context.Context, host Host, name string, ending Ending) error
}

// Ending is how a launch gives up a run: kill one that may be live, or clean the
// leftovers of one that a refusal ended before the harness started.
type Ending string

// The endings a launch asks of the host.
const (
	EndKill  Ending = "kill"
	EndClean Ending = "clean"
)

// Clock tells the time and waits.
type Clock interface {
	Now() time.Time
	Sleep(ctx context.Context, wait time.Duration) error
}

// Launch is one request to place a run. Candidates are tried in order and the first
// to admit gets the run.
type Launch struct {
	Probes     Prober
	Releases   Releases
	Remote     Remote
	Clock      Clock
	Out        io.Writer
	Err        io.Writer
	Deadline   time.Time
	Name       string
	Candidates []Host
	Request    Request
}

// Execute sends the run to the first host that admits it, starts it, and confirms the start.
// It prints the outcome and returns the caller's exit code.
func (l Launch) Execute(ctx context.Context, files Files) int {
	host, ok := l.admit(ctx)
	if !ok {
		return ExitRefused
	}

	// The build is chosen after admission, so a replaced host gets its own.
	build, err := l.Releases.Asset(host.OS, host.Arch)
	if err != nil {
		l.sayf(l.Err, "%s: no release build for %s/%s: %v", l.Name, host.OS, host.Arch, err)

		return ExitRefused
	}

	err = l.send(ctx, host, files, build)

	if err != nil {
		return l.startFailed(ctx, host, err)
	}

	return l.poll(ctx, host)
}

// send sends the run and starts it. Both ssh calls stop at the startup deadline.
func (l Launch) send(ctx context.Context, host Host, files Files, build Asset) error {
	bound, cancel := l.within(ctx, l.Deadline)
	defer cancel()

	err := l.Remote.Send(bound, host, l.Name, files, build)
	if err != nil {
		return err
	}

	return l.Remote.Start(bound, host, l.Name)
}

// within bounds an ssh call by the time left before limit. An overdue limit gives a
// context that is already done, so the call fails without waiting on the host.
func (l Launch) within(ctx context.Context, limit time.Time) (context.Context, context.CancelFunc) {
	return context.WithTimeout(ctx, max(limit.Sub(l.Clock.Now()), 0))
}

func (l Launch) sayf(out io.Writer, format string, args ...any) {
	_, err := fmt.Fprintf(out, format+"\n", args...)
	if err != nil {
		return
	}
}

func (l Launch) admit(ctx context.Context) (Host, bool) {
	var (
		last error
		none Host
	)

	for _, host := range l.Candidates {
		warning, err := Admit(ctx, host, l.Request, l.Probes)
		if err == nil {
			if warning != "" {
				l.sayf(l.Err, "%s", warning)
			}

			return host, true
		}

		last = err
	}

	l.sayf(l.Err, "%v", last)

	return none, false
}

func isCode(err error, code int) bool {
	failure, ok := errors.AsType[*RemoteError](err)

	return ok && failure.Code == code
}

// startFailed reports a failed send or start. A refused or taken name is the caller's 1;
// a lost link leaves the run possibly live, so its owner claim stays and the code is 75.
func (l Launch) startFailed(ctx context.Context, host Host, err error) int {
	if isCode(err, remoteCollision) {
		l.sayf(l.Out, "%s: launch failed host=%s phase=remote-failed\n%v", l.Name, host.Name, err)

		return ExitRefused
	}

	if isCode(l.Remote.Owned(ctx, host, l.Name), remoteCollision) {
		l.sayf(l.Err, "%s: not the owner of this run", l.Name)

		return ExitRefused
	}

	if _, remote := errors.AsType[*RemoteError](err); remote {
		l.sayf(l.Out, "%s: launch failed host=%s phase=remote-failed\n%v", l.Name, host.Name, err)

		return ExitRefused
	}

	l.sayf(l.Out, "%s: launch unconfirmed host=%s phase=unreachable", l.Name, host.Name)

	return ExitUnreachable
}

func (l Launch) poll(ctx context.Context, host Host) int {
	limit := l.Deadline

	for {
		bound, cancel := l.within(ctx, limit)
		reading, err := l.Remote.Read(bound, host, l.Name)

		cancel()

		if err != nil {
			return l.unconfirmed(ctx, host, "unreachable")
		}

		limit = l.Deadline
		if reading.Phase == PhaseShims {
			limit = limit.Add(shimWindow)
		}

		switch {
		case reading.Exited:
			return l.finish(ctx, host, reading)
		case reading.Launched:
			l.sayf(l.Out, "%s: launched host=%s account=%s", l.Name, host.Name, host.Account)

			return 0
		case !l.Clock.Now().Before(limit):
			return l.unconfirmed(ctx, host, reading.Phase)
		}

		if l.Clock.Sleep(ctx, pollEvery) != nil {
			return ExitRefused
		}
	}
}

// finish prints a run that ended during startup. A refusal before the harness started
// frees the name; the same codes after it are the harness's own and read as 1.
func (l Launch) finish(ctx context.Context, host Host, reading Reading) int {
	l.sayf(l.Out, "%s: exit_code=%d\n%s", l.Name, reading.ExitCode, reading.Text)

	if reading.ExitCode != 0 && !reading.Launched {
		err := l.Remote.End(ctx, host, l.Name, EndClean)
		if err != nil {
			l.sayf(l.Err, "%s: clean failed: %v", l.Name, err)
		}
	}

	if reading.Launched && (reading.ExitCode == ExitSlotFull || reading.ExitCode == ExitReviewReserve) {
		return ExitRefused
	}

	return reading.ExitCode
}

// unconfirmed kills a run whose start was not seen by the deadline.
func (l Launch) unconfirmed(ctx context.Context, host Host, phase string) int {
	l.sayf(l.Out, "%s: launch unconfirmed host=%s phase=%s", l.Name, host.Name, phase)

	err := l.Remote.End(ctx, host, l.Name, EndKill)
	if err != nil {
		l.sayf(l.Err, "%s: kill failed: %v", l.Name, err)
	}

	return ExitRefused
}
