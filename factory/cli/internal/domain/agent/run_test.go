// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"context"
	"errors"
	"slices"
	"strconv"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/agent"
)

const (
	reqBuild   = `{"profile":"build"}`
	stepClaim  = "claim"
	stepUnlock = "unlock"
)

var errBoom = errors.New("boom")

// fake records every call and write in order, so tests read the whole run.
type fake struct {
	lockErr error
	claim   error
	reserve error
	harness *int
	rescued agent.Published
	files   map[string]bool
	rescue  error
	late    string
	calls   []string
	shims   bool
}

func (f *fake) Exists(name string) bool { return f.files[name] }

func (f *fake) Write(name, text string) error {
	f.calls = append(f.calls, "write "+name+"="+text)

	return nil
}

func (f *fake) Claim() error {
	f.calls = append(f.calls, stepClaim)

	return f.claim
}

func (f *fake) Lock() (func(), error) {
	f.calls = append(f.calls, "lock")

	if f.late != "" {
		f.files = map[string]bool{f.late: true}
	}

	return func() { f.calls = append(f.calls, stepUnlock) }, f.lockErr
}

func (f *fake) Sweep(context.Context) error {
	f.calls = append(f.calls, "sweep")

	return nil
}

func (f *fake) Reserve() (func(), error) {
	f.calls = append(f.calls, "reserve")

	return func() { f.calls = append(f.calls, "release") }, f.reserve
}

func (f *fake) Check(context.Context) error {
	f.calls = append(f.calls, "check")

	return nil
}

func (f *fake) Workspace(context.Context) error {
	f.calls = append(f.calls, "workspace")

	return nil
}

func (f *fake) NeedsShims() bool { return f.shims }

func (f *fake) BuildShims(context.Context) error {
	f.calls = append(f.calls, "shims")

	return nil
}

func (f *fake) Run(context.Context) (int, error) {
	f.calls = append(f.calls, "harness")

	return *f.harness, nil
}

func (f *fake) Rescue(_ context.Context, code int) (agent.Published, error) {
	f.calls = append(f.calls, "rescue "+strconv.Itoa(code))

	return f.rescued, f.rescue
}

type executeCase struct {
	set  func(*fake)
	name string
	raw  string
	want []string
	code int
}

// ran joins the steps a run took, in order.
func ran(parts ...[]string) []string { return slices.Concat(parts...) }

func steps(names ...string) []string { return names }

func admitted() []string { return steps(stepClaim, "lock", "write mode=acp", "sweep", "reserve") }

// endRecord is the end a run writes: the phase, who set the code, then the code.
func endRecord(code int, producer string) []string {
	return steps("write phase=ended", "write exit_producer="+producer, "write exit_code="+strconv.Itoa(code)+"\n")
}

func setup() []string {
	return steps("write phase=check", "check", "write phase=workspace", "workspace")
}

func released() []string { return steps("release", stepUnlock) }

func noRunner() []string {
	return ran(
		steps("write log=no harness runner is attached\n", "rescue 202", "write pr=none"),
		endRecord(202, "wrapper"), released(),
	)
}

// ended is a run that fails at admission, after the sweep and before any phase.
func ended(reason string, code int) []string {
	return ran(admitted(), steps("write log=run refused: "+reason+"\n"), endRecord(code, "gate"), steps(stepUnlock))
}

// refusedAtIntake is a run that fails after the lock and before the sweep.
func refusedAtIntake(reason string) []string {
	return ran(
		steps(stepClaim, "lock", "write log=run refused: "+reason+"\n"), endRecord(1, "wrapper"), steps(stepUnlock),
	)
}

func completedCases() []executeCase {
	return []executeCase{
		{
			name: "no harness ends with 202 after every phase", raw: reqBuild, set: func(*fake) {}, code: 202,
			want: ran(admitted(), setup(), steps("write phase=brief"), noRunner()),
		},
		{
			name: "shims built means no brief", raw: reqBuild, set: func(f *fake) { f.shims = true }, code: 202,
			want: ran(admitted(), setup(), steps("write phase=shims", "shims"), noRunner()),
		},
		{
			name: "harness exit is the end record", raw: reqBuild, code: 0,
			set: func(f *fake) { f.harness = new(int) },
			want: ran(
				admitted(), setup(), steps("write phase=brief", "harness", "rescue 0", "write pr=none"),
				endRecord(0, "harness"), released(),
			),
		},
		{
			name: "a failed PR lookup after harness exit 11 is recorded as unknown", raw: reqBuild, code: 11,
			set: func(f *fake) {
				f.harness = new(int)
				*f.harness = 11
				f.rescued = agent.Published{Branch: "agent/example", PR: agent.PRUnknown, Publication: ""}
			},
			want: ran(
				admitted(), setup(),
				steps(
					"write phase=brief", "harness", "write log=harness exited: 11\n", "rescue 11",
					"write branch=agent/example", "write pr=unknown",
				),
				endRecord(11, "harness"), released(),
			),
		},
		{
			name: "a found PR and publication are recorded", raw: reqBuild, code: 0,
			set: func(f *fake) {
				f.harness = new(int)
				f.rescued = agent.Published{Branch: "agent/example", PR: 42, Publication: "pushed"}
			},
			want: ran(
				admitted(), setup(),
				steps(
					"write phase=brief", "harness", "rescue 0", "write branch=agent/example", "write pr=42",
					"write publication=pushed",
				),
				endRecord(0, "harness"), released(),
			),
		},
		{
			name: "a failed rescue is logged and the PR is unknown", raw: reqBuild, code: 0,
			set: func(f *fake) {
				f.harness = new(int)
				f.rescue = errBoom
			},
			want: ran(
				admitted(), setup(),
				steps(
					"write phase=brief", "harness", "rescue 0", "write log=fault publication failed\n",
					"write pr=unknown",
				),
				endRecord(0, "harness"), released(),
			),
		},
		{
			name: "headless mode is recorded", raw: `{"profile":"build","mode":"headless"}`, code: 202,
			set: func(*fake) {},
			want: ran(
				steps(stepClaim, "lock", "write mode=headless", "sweep", "reserve"), setup(),
				steps("write phase=brief"), noRunner(),
			),
		},
	}
}

func reserveCase(name string, err error, code int) executeCase {
	return executeCase{
		name: name, raw: reqBuild, code: code, want: ended(err.Error(), code),
		set: func(f *fake) { f.reserve = err },
	}
}

func refusedCases() []executeCase {
	return []executeCase{
		reserveCase("full host is refused with 200 after the sweep", agent.ErrSlotFull, 200),
		reserveCase("review reserve is 201", agent.ErrReviewReserve, 201),
		{
			name: "review profile is refused at intake", raw: `{"profile":"review"}`, set: func(*fake) {}, code: 1,
			want: refusedAtIntake("review profile is not supported"),
		},
		{
			name: "an unknown mode is refused at intake", raw: `{"profile":"build","mode":"batch"}`,
			set: func(*fake) {}, code: 1, want: refusedAtIntake("mode is not supported"),
		},
		{
			name: "start ref is refused at intake", raw: `{"profile":"build","start_ref":"main"}`,
			set: func(*fake) {}, code: 1, want: refusedAtIntake("start_ref is not supported"),
		},
		{
			name: "duplicate run writes nothing", raw: reqBuild, code: 1, want: nil,
			set: func(f *fake) { f.files = map[string]bool{"exit_code": true} },
		},
		{
			name: "claim failure writes nothing", raw: reqBuild, code: 1, want: steps(stepClaim),
			set: func(f *fake) { f.claim = errBoom },
		},
		{
			name: "lock failure writes nothing", raw: reqBuild, code: 1, want: steps(stepClaim, "lock"),
			set: func(f *fake) { f.lockErr = errBoom },
		},
		{
			name: "run started while waiting for the lock writes nothing", raw: reqBuild, code: 1,
			set: func(f *fake) { f.late = "pgid" }, want: steps(stepClaim, "lock", stepUnlock),
		},
	}
}

func TestExecute(t *testing.T) {
	t.Parallel()

	for _, test := range slices.Concat(completedCases(), refusedCases()) {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			host := &fake{
				lockErr: nil, claim: nil, reserve: nil, harness: nil,
				files: nil, late: "", calls: nil, shims: false, rescue: nil,
				rescued: agent.Published{Branch: "", Publication: "", PR: agent.PRNone},
			}
			test.set(host)

			run := agent.Run{Records: host, Host: host, Setup: host, Harness: nil, Rescue: host}
			if host.harness != nil {
				run.Harness = host
			}

			code, err := run.Execute(t.Context(), []byte(test.raw))
			if code != test.code || (code != 0) != (err != nil) {
				t.Fatalf("Execute = %d, %v; want %d", code, err, test.code)
			}

			if !slices.Equal(host.calls, test.want) {
				t.Fatalf("calls = %q\nwant    %q", host.calls, test.want)
			}
		})
	}
}
