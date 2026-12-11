// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"bytes"
	"context"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/handoff"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/agent"
)

// remote answers every read as launched and records the build it was sent.
type remote struct {
	handoff.Remote[agent.Host]

	sent string
}

func (r *remote) Send(_ context.Context, host agent.Host, _ string, _ handoff.Files, build handoff.Asset) error {
	r.sent = host.Name + ":" + build.Name

	return nil
}

func (*remote) Start(context.Context, agent.Host, string) error { return nil }

func (*remote) Read(context.Context, agent.Host, string) (handoff.Reading, error) {
	return handoff.Reading{Phase: agent.PhaseBrief, Text: "", ExitCode: 0, Exited: false, Launched: true}, nil
}

// The first host is full, so the second admits the run and its own build is sent.
func TestLaunchSendsTheBuildOfTheAdmittedHost(t *testing.T) {
	t.Parallel()

	first, second := host(), host()
	first.Name, second.Name, second.Arch = "a", "b", "amd64"

	probe := &probes{text: map[string]string{"a": quiet, "b": quiet}, full: map[string]bool{"a": true}, calls: 0}
	far := &remote{Remote: nil, sent: ""}
	out := new(bytes.Buffer)

	code := agent.Launch{
		Probes: probe, Remote: far, Now: time.Now, Out: out, Err: out, Name: "run-1", Request: request(),
		Build: func(os agent.OS, arch string) (handoff.Asset, error) {
			return handoff.Asset{Name: string(os) + "-" + arch, SHA256: "", Bytes: nil}, nil
		},
		Sleep:      func(context.Context, time.Duration) error { return nil },
		Deadline:   time.Now().Add(time.Minute),
		Candidates: []agent.Host{first, second},
	}.Execute(t.Context(), handoff.Files{Request: nil, Prompt: nil, Schema: nil, Scan: nil})

	if code != 0 || far.sent != "b:linux-amd64" {
		t.Errorf("code = %d, sent = %q, out %q", code, far.sent, out.String())
	}
}
