// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"bytes"
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/agent"
)

var errUnknown = errors.New("no such build")

type releases struct{}

func (releases) Asset(os agent.OS, arch string) (agent.Asset, error) {
	if arch == "" {
		return agent.Asset{}, errUnknown
	}

	return agent.Asset{Name: "tbhbdev-" + string(os) + "-" + arch, SHA256: "d-" + arch, Bytes: nil}, nil
}

// fakeHost plays the remote side: it records calls and answers from its script.
type fakeHost struct {
	sendErr, startErr, readErr, ownedErr error
	sent                                 []string
	calls                                []string
	readings                             []agent.Reading
	stall                                bool
}

func (f *fakeHost) Send(_ context.Context, host agent.Host, _ string, _ agent.Files, build agent.Asset) error {
	f.sent = append(f.sent, host.Name+":"+build.Name+":"+build.SHA256)

	return f.sendErr
}

func (f *fakeHost) Start(context.Context, agent.Host, string) error { return f.startErr }

func (f *fakeHost) Read(ctx context.Context, _ agent.Host, _ string) (agent.Reading, error) {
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

func (f *fakeHost) Owned(context.Context, agent.Host, string) error {
	f.calls = append(f.calls, "owned")

	return f.ownedErr
}

func (f *fakeHost) End(_ context.Context, _ agent.Host, _ string, ending agent.Ending) error {
	f.calls = append(f.calls, string(ending))

	return nil
}

// clock moves forward only when the launcher sleeps.
type clock struct{ now time.Time }

func (c *clock) Now() time.Time { return c.now }

func (c *clock) Sleep(_ context.Context, wait time.Duration) error {
	c.now = c.now.Add(wait)

	return nil
}

const phaseBrief = "brief"

func noFiles() agent.Files { return agent.Files{Request: nil, Prompt: nil, Schema: nil, Scan: nil} }

func reading(phase string, exited bool, code int, launched bool) agent.Reading {
	return agent.Reading{Phase: phase, Text: "", ExitCode: code, Exited: exited, Launched: launched}
}

type rig struct {
	remote *fakeHost
	probes *probes
	out    *bytes.Buffer
	err    *bytes.Buffer
	launch *agent.Launch
}

func newRig(hosts ...agent.Host) *rig {
	start := time.Unix(0, 0)
	run := &rig{
		remote: &fakeHost{
			sendErr: nil, startErr: nil, readErr: nil, ownedErr: nil, sent: nil, calls: nil,
			readings: []agent.Reading{reading("check", false, 0, false)},
		},
		probes: &probes{text: map[string]string{}, full: map[string]bool{}, calls: 0},
		out:    new(bytes.Buffer),
		err:    new(bytes.Buffer),
		launch: nil,
	}

	for _, candidate := range hosts {
		run.probes.text[candidate.Name] = quiet
	}

	run.launch = &agent.Launch{
		Probes: run.probes, Releases: releases{}, Remote: run.remote, Clock: &clock{now: start},
		Out: run.out, Err: run.err, Name: "run-1", Candidates: hosts, Request: request(),
		Deadline: start.Add(10 * time.Second),
	}

	return run
}

func (r *rig) expect(t *testing.T, want int) {
	t.Helper()

	if code := r.launch.Execute(t.Context(), noFiles()); code != want {
		t.Errorf("code = %d, want %d; out %q, err %q", code, want, r.out.String(), r.err.String())
	}
}

func target(name, arch string) agent.Host {
	got := host()
	got.Name, got.Arch, got.Account = name, arch, "acct"

	return got
}

func TestLaunchStartsAndPrintsLaunched(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"))
	run.remote.readings = []agent.Reading{reading("check", false, 0, false), reading(phaseBrief, false, 0, true)}

	run.expect(t, 0)

	if got := run.out.String(); got != "run-1: launched host=a account=acct\n" {
		t.Errorf("out = %q", got)
	}
}

// V2: the first host is full, so the second host's build is sent.
func TestLaunchSendsTheAdmittedHostsBuild(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"), target("b", "amd64"))
	run.probes.full["a"] = true
	run.remote.readings = []agent.Reading{reading(phaseBrief, false, 0, true)}

	run.expect(t, 0)

	if len(run.remote.sent) != 1 || run.remote.sent[0] != "b:tbhbdev-linux-amd64:d-amd64" {
		t.Errorf("sent = %v, want only b's amd64 build", run.remote.sent)
	}
}

func TestLaunchSendsNothingWhenRefused(t *testing.T) {
	t.Parallel()

	full := newRig(target("a", "arm64"))
	full.probes.full["a"] = true
	unbuilt := newRig(target("a", ""))

	for _, run := range []*rig{full, unbuilt} {
		run.expect(t, agent.ExitRefused)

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
			failure := &agent.RemoteError{Code: remote, Detail: "refused"}

			if step == "send" {
				run.remote.sendErr = failure
			} else {
				run.remote.startErr = failure
			}

			run.expect(t, 1)

			if !strings.Contains(run.out.String(), "remote-failed") {
				t.Errorf("%s exit %d: out = %q", step, remote, run.out.String())
			}
		}
	}
}

// AC2: a lost link is 75; the owner check's 73 turns it into 1.
func TestLaunchLostLinkIsUnreachableUnlessOwnerCheckSays73(t *testing.T) {
	t.Parallel()

	lost := newRig(target("a", "arm64"))
	lost.remote.sendErr = agent.ErrLink

	lost.expect(t, agent.ExitUnreachable)

	if !strings.Contains(lost.out.String(), "phase=unreachable") {
		t.Errorf("out = %q", lost.out.String())
	}

	taken := newRig(target("a", "arm64"))
	taken.remote.startErr = agent.ErrLink
	taken.remote.ownedErr = &agent.RemoteError{Code: 73, Detail: "not owner"}

	taken.expect(t, 1)
}

// AC3: a run not started by the deadline is killed and the launch exits 1.
func TestLaunchKillsARunNotStartedByTheDeadline(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"))

	run.expect(t, 1)

	if !strings.Contains(run.out.String(), "launch unconfirmed host=a phase=check") {
		t.Errorf("out = %q", run.out.String())
	}

	if strings.Join(run.remote.calls, ",") != "kill" {
		t.Errorf("calls = %v, want kill", run.remote.calls)
	}
}

func TestLaunchShimsPhaseGetsMoreTime(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"))
	run.launch.Deadline = time.Unix(0, 0).Add(time.Second)
	run.remote.readings = []agent.Reading{
		reading("shims", false, 0, false), reading("shims", false, 0, false), reading("shims", false, 0, false),
		reading("shims", false, 0, false), reading(phaseBrief, false, 0, true),
	}

	run.expect(t, 0)
}

// AC4: slot refusals keep their codes before the harness starts and read as 1 after it.
func TestLaunchSlotRefusalCodes(t *testing.T) {
	t.Parallel()

	cases := []struct {
		reading agent.Reading
		want    int
		cleaned bool
	}{
		{reading("check", true, 200, false), 200, true},
		{reading("check", true, 201, false), 201, true},
		{reading(phaseBrief, true, 200, true), 1, false},
		{reading(phaseBrief, true, 201, true), 1, false},
	}

	for _, scenario := range cases {
		run := newRig(target("a", "arm64"))
		run.remote.readings = []agent.Reading{scenario.reading}

		run.expect(t, scenario.want)

		if got := strings.Contains(strings.Join(run.remote.calls, ","), "clean"); got != scenario.cleaned {
			t.Errorf("%+v: cleaned = %v, want %v", scenario.reading, got, scenario.cleaned)
		}
	}
}

func TestLaunchUnreadableRunIsKilled(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"))
	run.remote.readErr = agent.ErrLink

	run.expect(t, 1)

	if !strings.Contains(run.out.String(), "phase=unreachable") || strings.Join(run.remote.calls, ",") != "kill" {
		t.Errorf("out = %q, calls = %v", run.out.String(), run.remote.calls)
	}
}

// A status read that stalls is cut off at the deadline and the run is killed.
func TestLaunchStalledReadIsCutOffAndKilled(t *testing.T) {
	t.Parallel()

	run := newRig(target("a", "arm64"))
	run.launch.Deadline = time.Unix(0, 0).Add(50 * time.Millisecond)
	run.remote.stall = true

	run.expect(t, 1)

	if !strings.Contains(run.out.String(), "phase=unreachable") || strings.Join(run.remote.calls, ",") != "kill" {
		t.Errorf("out = %q, calls = %v", run.out.String(), run.remote.calls)
	}
}
