// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"bytes"
	"context"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/handoff"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/agent"
)

// remote plays the host's side: it records what was sent and answers every read from one reading.
type remote struct {
	sent    []string
	ended   []bool
	reading handoff.Reading
}

func (r *remote) Send(_ context.Context, host agent.Host, _ string, _ handoff.Files, build handoff.Asset) error {
	r.sent = append(r.sent, host.Name+":"+build.Name)

	return nil
}

func (*remote) Start(context.Context, agent.Host, string) error { return nil }

func (r *remote) Read(context.Context, agent.Host, string) (handoff.Reading, error) {
	return r.reading, nil
}

func (*remote) Owned(context.Context, agent.Host, string) error { return nil }

func (r *remote) End(_ context.Context, _ agent.Host, _ string, clean bool) error {
	r.ended = append(r.ended, clean)

	return nil
}

func launchOf(hosts []agent.Host, probe *probes, far *remote, out *bytes.Buffer) agent.Launch {
	start := time.Unix(0, 0)

	return agent.Launch{
		Probes: probe,
		Build: func(os agent.OS, arch string) (handoff.Asset, error) {
			return handoff.Asset{Name: string(os) + "-" + arch, SHA256: "", Bytes: nil}, nil
		},
		Remote: far, Now: func() time.Time { return start },
		Sleep: func(context.Context, time.Duration) error { return nil },
		Out:   out, Err: out, Deadline: start.Add(time.Second), Name: "run-1",
		Candidates: hosts, Request: request(),
	}
}

func ready(phase string, code int, launched, exited bool) handoff.Reading {
	return handoff.Reading{Phase: phase, Text: "", ExitCode: code, Exited: exited, Launched: launched}
}

func named(name, arch string) agent.Host {
	got := host()
	got.Name, got.Arch, got.Account = name, arch, "acct"

	return got
}

func noFiles() handoff.Files { return handoff.Files{Request: nil, Prompt: nil, Schema: nil, Scan: nil} }

// The first host is full, so the second host admits the run and its own build is sent.
func TestLaunchSendsTheBuildOfTheAdmittedHost(t *testing.T) {
	t.Parallel()

	probe := &probes{text: map[string]string{"a": quiet, "b": quiet}, full: map[string]bool{"a": true}, calls: 0}
	far := &remote{sent: nil, ended: nil, reading: ready(agent.PhaseBrief, 0, true, false)}
	out := new(bytes.Buffer)

	code := launchOf([]agent.Host{named("a", "arm64"), named("b", "amd64")}, probe, far, out).
		Execute(t.Context(), noFiles())

	if code != 0 || len(far.sent) != 1 || far.sent[0] != "b:linux-amd64" ||
		!strings.Contains(out.String(), "run-1: launched host=b account=acct\n") {
		t.Errorf("code = %d, sent = %v, out %q", code, far.sent, out.String())
	}
}

// A slot refusal keeps its code before the harness starts and reads as 1 after it.
func TestLaunchReadsSlotRefusalsAfterTheHarnessAsOne(t *testing.T) {
	t.Parallel()

	cases := []struct {
		reading handoff.Reading
		want    int
	}{
		{ready("check", agent.ExitSlotFull, false, true), agent.ExitSlotFull},
		{ready("check", agent.ExitReviewReserve, false, true), agent.ExitReviewReserve},
		{ready(agent.PhaseBrief, agent.ExitSlotFull, true, true), agent.ExitRefused},
	}

	for _, scenario := range cases {
		probe := &probes{text: map[string]string{"a": quiet}, full: nil, calls: 0}
		far := &remote{sent: nil, ended: nil, reading: scenario.reading}

		code := launchOf([]agent.Host{named("a", "arm64")}, probe, far, new(bytes.Buffer)).
			Execute(t.Context(), noFiles())
		if code != scenario.want {
			t.Errorf("%+v: code = %d, want %d", scenario.reading, code, scenario.want)
		}
	}
}
