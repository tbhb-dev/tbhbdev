// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent

import (
	"context"
	"io"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/handoff"
)

// Target names the host for the handoff's output and build lookup.
func (h Host) Target() handoff.Target {
	return handoff.Target{Name: h.Name, Account: h.Account, OS: string(h.OS), Arch: h.Arch}
}

// Launch is one request to place a run. Candidates are tried in order and the first
// to admit gets the run. The handoff package does the sending and the start.
type Launch struct {
	Probes     Prober
	Build      func(os OS, arch string) (handoff.Asset, error)
	Remote     handoff.Remote[Host]
	Now        func() time.Time
	Sleep      func(ctx context.Context, wait time.Duration) error
	Out        io.Writer
	Err        io.Writer
	Deadline   time.Time
	Name       string
	Candidates []Host
	Request    Request
}

// Execute sends the run to the first host that admits it, starts it, and confirms the start.
// It prints the outcome and returns the caller's exit code.
func (l Launch) Execute(ctx context.Context, files handoff.Files) int {
	return handoff.Launch[Host]{
		Admit: func(ctx context.Context, host Host) (string, error) {
			return Admit(ctx, host, l.Request, l.Probes)
		},
		Build:  func(host Host) (handoff.Asset, error) { return l.Build(host.OS, host.Arch) },
		Remote: l.Remote, Now: l.Now, Sleep: l.Sleep, Out: l.Out, Err: l.Err,
		// A slot refusal after the harness started is the harness's own exit, so it reads as 1.
		SlowPhase: PhaseShims, HarnessCodes: []int{ExitSlotFull, ExitReviewReserve},
		Deadline: l.Deadline, Name: l.Name, Candidates: l.Candidates,
	}.Execute(ctx, files)
}
