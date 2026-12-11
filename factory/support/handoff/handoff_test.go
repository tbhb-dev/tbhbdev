// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package handoff_test

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/handoff"
)

var errUnknown = errors.New("no such build")

var errLink = errors.New("ssh link failed")

// box is a host the launch can target.
type box struct{ name, arch, account string }

func (b box) Target() handoff.Target {
	return handoff.Target{Name: b.name, Account: b.account, OS: "linux", Arch: b.arch}
}

var errFull = errors.New("no free slot")

const (
	slotFull      = 200
	reviewReserve = 201
)

func release(host box) (handoff.Asset, error) {
	if host.arch == "" {
		return handoff.Asset{}, errUnknown
	}

	return handoff.Asset{Name: "tbhbdev-linux-" + host.arch, SHA256: "d-" + host.arch, Bytes: nil}, nil
}

// fakeHost plays the remote side: it records calls and answers from its script.
type fakeHost struct {
	sendErr, startErr, readErr, ownedErr error
	sent                                 []string
	calls                                []string
	readings                             []handoff.Reading
	stall                                bool
}

func (f *fakeHost) Send(_ context.Context, host box, _ string, _ handoff.Files, build handoff.Asset) error {
	f.sent = append(f.sent, host.name+":"+build.Name+":"+build.SHA256)

	return f.sendErr
}

func (f *fakeHost) Start(context.Context, box, string) error { return f.startErr }

func (f *fakeHost) Read(ctx context.Context, _ box, _ string) (handoff.Reading, error) {
	if f.stall {
		<-ctx.Done()

		return reading("", false, 0, false), ctx.Err()
	}

	if f.readErr != nil {
		return reading("", false, 0, false), f.readErr
	}

	reading := f.readings[0]
	if len(f.readings) > 1 {
		f.readings = f.readings[1:]
	}

	return reading, nil
}

func (f *fakeHost) Owned(context.Context, box, string) error {
	f.calls = append(f.calls, "owned")

	return f.ownedErr
}

func (f *fakeHost) End(_ context.Context, _ box, _ string, clean bool) error {
	f.calls = append(f.calls, map[bool]string{true: "clean", false: "kill"}[clean])

	return nil
}

// clock moves forward only when the launcher sleeps.
type clock struct{ now time.Time }

func (c *clock) sleep(_ context.Context, wait time.Duration) error {
	c.now = c.now.Add(wait)

	return nil
}

const killed = "kill"

func noFiles() handoff.Files { return handoff.Files{Request: nil, Prompt: nil, Schema: nil, Scan: nil} }

func reading(phase string, exited bool, code int, launched bool) handoff.Reading {
	return handoff.Reading{Phase: phase, Text: "", ExitCode: code, Exited: exited, Launched: launched}
}

type rig struct {
	remote *fakeHost
	full   map[string]bool
	out    *bytes.Buffer
	err    *bytes.Buffer
	launch *handoff.Launch[box]
}

func (r *rig) admit(_ context.Context, host box) (string, error) {
	if r.full[host.name] {
		return "", fmt.Errorf("%s: %w", host.name, errFull)
	}

	return "", nil
}

func newRig(hosts ...box) *rig {
	start := time.Unix(0, 0)
	run := &rig{
		remote: &fakeHost{
			sendErr: nil, startErr: nil, readErr: nil, ownedErr: nil, sent: nil, calls: nil,
			readings: []handoff.Reading{reading("check", false, 0, false)}, stall: false,
		},
		full:   map[string]bool{},
		out:    new(bytes.Buffer),
		err:    new(bytes.Buffer),
		launch: nil,
	}

	tick := &clock{now: start}
	run.launch = &handoff.Launch[box]{
		Admit: run.admit, Build: release, Remote: run.remote, Now: func() time.Time { return tick.now },
		Sleep: tick.sleep, Out: run.out, Err: run.err, SlowPhase: "shims",
		HarnessCodes: []int{slotFull, reviewReserve}, Name: "run-1", Candidates: hosts,
		Deadline: start.Add(10 * time.Second),
	}

	return run
}

// expect runs the launch and wants its exit code and, when given, a fragment of its output.
func (r *rig) expect(t *testing.T, want int, fragment string) {
	t.Helper()

	code := r.launch.Execute(t.Context(), noFiles())
	if code != want || !strings.Contains(r.out.String(), fragment) {
		t.Errorf("code = %d, want %d; out %q (want %q), err %q", code, want, r.out.String(), fragment, r.err.String())
	}
}

func target(name, arch string) box {
	return box{name: name, arch: arch, account: "acct"}
}

// V2: the first host is full, so the second host's build is sent.
func TestLaunchSendsTheAdmittedHostsBuild(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"), target("b", "amd64"))
	run.full["a"] = true
	run.remote.readings = []handoff.Reading{reading("brief", false, 0, true)}

	run.expect(t, 0, "run-1: launched host=b account=acct\n")

	if len(run.remote.sent) != 1 || run.remote.sent[0] != "b:tbhbdev-linux-amd64:d-amd64" {
		t.Errorf("sent = %v, want only b's amd64 build", run.remote.sent)
	}
}

func TestLaunchSendsNothingWhenRefused(t *testing.T) {
	t.Parallel()

	full := newRig(target("a", "arm64"))
	full.full["a"] = true
	unbuilt := newRig(target("a", ""))

	for _, run := range []*rig{full, unbuilt} {
		run.expect(t, handoff.ExitRefused, "")

		if len(run.remote.sent) != 0 {
			t.Errorf("sent = %v, err %q", run.remote.sent, run.err.String())
		}
	}

	if !strings.Contains(full.err.String(), "a: no free slot") {
		t.Errorf("err = %q", full.err.String())
	}
}

// AC1 and V1: the remote command's exit is 65 or 73; the caller's exit is 1 for both.
func TestLaunchRemoteExitsReachTheCallerAsOne(t *testing.T) {
	t.Parallel()

	for _, remote := range []int{65, 73} {
		for _, step := range []string{"send", "start"} {
			run := newRig(target("a", "arm64"))
			failure := &handoff.RemoteError{Code: remote, Detail: "refused"}

			if step == "send" {
				run.remote.sendErr = failure
			} else {
				run.remote.startErr = failure
			}

			run.expect(t, 1, "remote-failed")
		}
	}
}

// AC2: a lost link is 75; the owner check's 73 turns it into 1.
func TestLaunchLostLinkIsUnreachableUnlessOwnerCheckSays73(t *testing.T) {
	t.Parallel()

	lost := newRig(target("a", "arm64"))
	lost.remote.sendErr = errLink

	lost.expect(t, 75, "phase=unreachable")

	taken := newRig(target("a", "arm64"))
	taken.remote.startErr = errLink
	taken.remote.ownedErr = &handoff.RemoteError{Code: 73, Detail: "not owner"}

	taken.expect(t, 1, "")
}

// AC3: a run not started by the deadline is killed and the launch exits 1.
func TestLaunchKillsARunNotStartedByTheDeadline(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"))

	run.expect(t, 1, "launch unconfirmed host=a phase=check")

	if strings.Join(run.remote.calls, ",") != killed {
		t.Errorf("calls = %v, want kill", run.remote.calls)
	}
}

func TestLaunchShimsPhaseGetsMoreTime(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"))
	run.launch.Deadline = time.Unix(0, 0).Add(time.Second)

	run.remote.readings = slices.Repeat([]handoff.Reading{reading("shims", false, 0, false)}, 4)
	run.remote.readings = append(run.remote.readings, reading("brief", false, 0, true))

	run.expect(t, 0, "")
}

// AC4: slot refusals keep their codes before the harness starts and read as 1 after it.
func TestLaunchSlotRefusalCodes(t *testing.T) {
	t.Parallel()

	cases := []struct {
		reading handoff.Reading
		want    int
		cleaned bool
	}{
		{reading("check", true, 200, false), 200, true},
		{reading("check", true, 201, false), 201, true},
		{reading("brief", true, 200, true), 1, false},
		{reading("brief", true, 201, true), 1, false},
	}

	for _, scenario := range cases {
		run := newRig(target("a", "arm64"))
		run.remote.readings = []handoff.Reading{scenario.reading}

		run.expect(t, scenario.want, "")

		if got := strings.Contains(strings.Join(run.remote.calls, ","), "clean"); got != scenario.cleaned {
			t.Errorf("%+v: cleaned = %v, want %v", scenario.reading, got, scenario.cleaned)
		}
	}
}

// An unreadable status, or a read that stalls past the deadline, kills the run.
func TestLaunchUnreadableRunIsKilled(t *testing.T) {
	t.Parallel()

	unreadable := newRig(target("a", "arm64"))
	unreadable.remote.readErr = errLink

	stalled := newRig(target("a", "arm64"))
	stalled.launch.Deadline = time.Unix(0, 0).Add(50 * time.Millisecond)
	stalled.remote.stall = true

	for _, run := range []*rig{unreadable, stalled} {
		run.expect(t, 1, "phase=unreachable")

		if strings.Join(run.remote.calls, ",") != killed {
			t.Errorf("calls = %v, want kill", run.remote.calls)
		}
	}
}
