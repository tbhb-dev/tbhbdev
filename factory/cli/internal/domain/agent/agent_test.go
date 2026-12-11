// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"context"
	"errors"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/agent"
)

var errDown = errors.New("connection refused")

const quiet = "0.5 4 12582912 6291456 0 0 - -"

func host(name string) agent.Host {
	return agent.Host{
		Name: name, OS: agent.Linux, LoadLimit: 0,
		MinMemoryAvailablePercent: 20, MaxSwapUsedPercent: 80, MaxMemoryPressureAvg10: 10,
		MaxMemoryPressureLevel: 4, LimitsWarnOnly: false, MaxConcurrentRuns: 3,
	}
}

func request() agent.Request {
	return agent.Request{
		OS: agent.Linux, Profile: agent.Build, IgnoreLimits: false,
		RunMemoryMiB: 4096, ReviewMemoryMiB: 2048,
	}
}

// probes answers each host from a table and counts the calls.
type probes struct {
	text  map[string]string
	full  map[string]bool
	calls int
}

func (p *probes) Limits(_ context.Context, h agent.Host) (string, error) {
	p.calls++

	if p.text[h.Name] == "down" {
		return "", errDown
	}

	return p.text[h.Name], nil
}

func (p *probes) SlotFull(_ context.Context, h agent.Host) (bool, error) {
	p.calls++

	return p.full[h.Name], nil
}

func TestJudgeSwapCases(t *testing.T) {
	t.Parallel()

	cases := []struct{ name, probe, want string }{
		{"quiet", quiet, ""},
		{"fill with low pressure warns", "0.5 4 12582912 6291456 8191 8167 0.4 -", "warning: a: swap used 100% > 80%"},
		{"fill with no signal refuses", "0.5 4 12582912 6291456 8191 8167 - -", "a: swap used 100% > 80%; pass --ignore-limits"},
		{"fill with idle swap-in warns", "0.5 4 12582912 6291456 100 99 - 0", "warning: a: swap used 99% > 80%"},
		{"swap-in over limit refuses", "0.5 4 12582912 6291456 100 99 - 5000", "a: swap-in 5000 pages/s >= limit 1000; swap used 99% > 80%; pass --ignore-limits to launch anyway"},
		{"load", "4 4 12582912 6291456 0 0 - -", "a: load 4 >= limit 4; pass"},
		{"transport failure", "down", "a: cannot read host limits: connection refused; pass"},
		{"unreadable", "nonsense", "a: cannot read host limits: unparsable output; pass"},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			p := &probes{text: map[string]string{"a": tc.probe}}

			_, err := agent.Admit(t.Context(), host("a"), request(), p)
			if tc.want == "" || strings.HasPrefix(tc.want, "warning") {
				if err != nil {
					t.Fatalf("Admit() error = %v, want none", err)
				}

				return
			}

			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("Admit() error = %v, want %q", err, tc.want)
			}
		})
	}
}

func TestAdmitWarnsAndOverrides(t *testing.T) {
	t.Parallel()

	warn := host("a")
	warn.LimitsWarnOnly = true
	p := &probes{text: map[string]string{"a": "9 4 12582912 6291456 0 0 - -\n"}}

	warning, err := agent.Admit(t.Context(), warn, request(), p)
	if err != nil || warning != "warning: a: load 9 >= limit 4" {
		t.Fatalf("Admit() = %q, %v", warning, err)
	}

	p.text["a"], p.full = quiet, map[string]bool{"a": true}
	req := request()
	req.IgnoreLimits = true

	if _, err := agent.Admit(t.Context(), host("a"), req, p); err != nil {
		t.Fatalf("ignored limits still refused: %v", err)
	}

	req.IgnoreLimits = false

	_, err = agent.Admit(t.Context(), host("a"), req, p)
	if err == nil || err.Error() != "a: no free slot" {
		t.Fatalf("Admit() error = %v, want no free slot", err)
	}
}

func TestAdmitDisabledHostNeverProbes(t *testing.T) {
	t.Parallel()

	off := host("a")
	off.MaxConcurrentRuns = 0
	off.LimitsWarnOnly = true
	req := request()
	req.IgnoreLimits = true
	p := &probes{text: nil, full: nil, calls: 0}

	_, err := agent.Admit(t.Context(), off, req, p)
	if err == nil || err.Error() != "a: max_concurrent_runs is 0" || p.calls != 0 {
		t.Fatalf("Admit() = %v after %d probes", err, p.calls)
	}
}

func TestUnfitHostWarns(t *testing.T) {
	t.Parallel()

	p := &probes{text: map[string]string{"a": quiet + "\nunfit"}, full: nil, calls: 0}

	warning, err := agent.Admit(t.Context(), host("a"), request(), p)
	if err != nil || warning != "warning: a: host fitness check failed" {
		t.Fatalf("Admit() = %q, %v", warning, err)
	}
}
