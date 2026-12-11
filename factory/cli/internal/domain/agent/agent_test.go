// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"context"
	"errors"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/agent"
)

var errDown = errors.New("connection refused")

const quiet = "0.5 4 12582912 6291456 0 0 - -"

func host() agent.Host {
	return agent.Host{
		Name: "a", OS: agent.Linux, Arch: "", Account: "", LoadLimit: 0,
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

func (p *probes) Limits(_ context.Context, target agent.Host) (string, error) {
	p.calls++

	if p.text[target.Name] == "down" {
		return "", errDown
	}

	return p.text[target.Name], nil
}

func (p *probes) SlotFull(_ context.Context, target agent.Host) (bool, error) {
	p.calls++

	return p.full[target.Name], nil
}

func TestJudgeSwapCases(t *testing.T) {
	t.Parallel()

	const (
		head   = "0.5 4 12582912 6291456 "
		suffix = "; pass --ignore-limits to launch anyway"
	)

	cases := []struct{ name, probe, warning, refusal string }{
		{"quiet", quiet, "", ""},
		{"fill with low pressure warns", head + "8191 8167 0.4 -", "warning: a: swap used 100% > 80%", ""},
		{"fill with no signal refuses", head + "8191 8167 - -", "", "a: swap used 100% > 80%" + suffix},
		{"fill with idle swap-in warns", head + "100 99 - 0", "warning: a: swap used 99% > 80%", ""},
		{
			"swap-in over limit refuses", head + "100 99 - 5000", "",
			"a: swap-in 5000 pages/s >= limit 1000; swap used 99% > 80%" + suffix,
		},
		{"load", "4 4 12582912 6291456 0 0 - -", "", "a: load 4 >= limit 4" + suffix},
		{"transport failure", "down", "", "a: cannot read host limits: connection refused" + suffix},
		{"unreadable", "nonsense", "", "a: cannot read host limits: unparsable output" + suffix},
		{
			"unfit without a reading", "unfit", "",
			"a: cannot read host limits: unparsable output" + suffix + "\nwarning: a: host fitness check failed",
		},
	}

	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			p := &probes{text: map[string]string{"a": testCase.probe}, full: nil, calls: 0}

			warning, err := agent.Admit(t.Context(), host(), request(), p)
			if warning != testCase.warning || (err == nil) != (testCase.refusal == "") ||
				(err != nil && err.Error() != testCase.refusal) {
				t.Fatalf("Admit() = %q, %v; want %q, %q", warning, err, testCase.warning, testCase.refusal)
			}
		})
	}
}

func TestAdmitWarnsAndOverrides(t *testing.T) {
	t.Parallel()

	warn := host()
	warn.LimitsWarnOnly = true
	probe := &probes{text: map[string]string{"a": "9 4 12582912 6291456 0 0 - -\n"}, full: nil, calls: 0}

	warning, err := agent.Admit(t.Context(), warn, request(), probe)
	if err != nil || warning != "warning: a: load 9 >= limit 4" {
		t.Fatalf("Admit() = %q, %v", warning, err)
	}

	probe.text["a"], probe.full = quiet, map[string]bool{"a": true}
	req := request()
	req.IgnoreLimits = true

	_, err = agent.Admit(t.Context(), host(), req, probe)
	if err != nil {
		t.Fatalf("ignored limits still refused: %v", err)
	}

	req.IgnoreLimits = false

	_, err = agent.Admit(t.Context(), host(), req, probe)
	if err == nil || err.Error() != "a: no free slot" {
		t.Fatalf("Admit() error = %v, want no free slot", err)
	}
}

func TestAdmitDisabledHostNeverProbes(t *testing.T) {
	t.Parallel()

	off := host()
	off.MaxConcurrentRuns = 0
	off.LimitsWarnOnly = true
	req := request()
	req.IgnoreLimits = true
	probe := &probes{text: nil, full: nil, calls: 0}

	_, err := agent.Admit(t.Context(), off, req, probe)
	if err == nil || err.Error() != "a: max_concurrent_runs is 0" || probe.calls != 0 {
		t.Fatalf("Admit() = %v after %d probes", err, probe.calls)
	}
}

func TestUnfitHostWarns(t *testing.T) {
	t.Parallel()

	probe := &probes{text: map[string]string{"a": quiet + "\nunfit"}, full: nil, calls: 0}

	warning, err := agent.Admit(t.Context(), host(), request(), probe)
	if err != nil || warning != "warning: a: host fitness check failed" {
		t.Fatalf("Admit() = %q, %v", warning, err)
	}
}
