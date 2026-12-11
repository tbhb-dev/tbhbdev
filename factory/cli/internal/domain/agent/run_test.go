// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"slices"
	"strconv"
	"strings"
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
	lockErr   error
	claim     error
	reserve   error
	rescueErr error
	harness   *int
	files     map[string]bool
	records   map[string]string
	late      string
	outcome   agent.Outcome
	calls     []string
	shims     bool
}

func (f *fake) Exists(name string) bool { return f.files[name] }

func (f *fake) Write(name, text string) error {
	f.calls = append(f.calls, "write "+name+"="+text)
	f.records[name] = text

	return nil
}

func (f *fake) Rescue(_ context.Context, code int) (agent.Outcome, error) {
	f.calls = append(f.calls, "rescue "+strconv.Itoa(code))

	return f.outcome, f.rescueErr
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

func admitted() []string { return steps(stepClaim, "lock", "write mode=acp\n", "sweep", "reserve") }

func setup() []string {
	return steps("write phase=check", "check", "write phase=workspace", "workspace")
}

func released() []string { return steps("release", stepUnlock) }

func noRunner() []string {
	return ran(steps(
		"rescue 202", "write phase=ended", "write log=no harness runner is attached\n",
		"write exit_producer=wrapper", "write exit_code=202\n",
	), released())
}

// ended is a run that fails at admission, after the sweep and before any phase.
func ended(reason, code string) []string {
	return ran(admitted(), steps(
		"write log=run refused: "+reason+"\n", "write exit_producer=gate", "write exit_code="+code+"\n", stepUnlock,
	))
}

// refusedAtIntake is a run that fails after the lock and before the sweep.
func refusedAtIntake(reason string) []string {
	return steps(
		stepClaim, "lock", "write log=run refused: "+reason+"\n", "write exit_producer=gate",
		"write exit_code=1\n", stepUnlock,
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
			set:  func(f *fake) { f.harness = new(int) },
			want: ran(admitted(), setup(), steps(
				"write phase=brief", "harness", "rescue 0", "write phase=ended",
				"write exit_producer=harness", "write exit_code=0\n",
			), released()),
		},
		{
			name: "headless request is recorded", raw: `{"profile":"build","mode":"headless"}`, code: 0,
			set: func(f *fake) { f.harness = new(int) },
			want: ran(
				steps(stepClaim, "lock", "write mode=headless\n", "sweep", "reserve"), setup(),
				steps(
					"write phase=brief", "harness", "rescue 0", "write phase=ended",
					"write exit_producer=harness", "write exit_code=0\n",
				), released(),
			),
		},
		{
			name: "rescue writes the work before the end, and a failed rescue is logged", raw: reqBuild, code: 11,
			set: func(f *fake) {
				code := 11
				f.harness = &code
				f.outcome = agent.Outcome{Branch: "agent/x", PR: 42, Publication: "published"}
			},
			want: ran(admitted(), setup(), steps(
				"write phase=brief", "harness", "rescue 11", "write branch=agent/x", "write pr=42",
				"write publication=published", "write phase=ended", "write log=harness exited: 11\n",
				"write exit_producer=harness", "write exit_code=11\n",
			), released()),
		},
		{
			name: "failed rescue is logged and the end still follows", raw: reqBuild, code: 0,
			set: func(f *fake) {
				f.harness = new(int)
				f.rescueErr = errBoom
			},
			want: ran(admitted(), setup(), steps(
				"write phase=brief", "harness", "rescue 0", "write log=fault publication failed\n",
				"write phase=ended", "write exit_producer=harness", "write exit_code=0\n",
			), released()),
		},
	}
}

func reserveCase(name string, err error, code int) executeCase {
	return executeCase{
		name: name, raw: reqBuild, code: code, want: ended(err.Error(), strconv.Itoa(code)),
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
			name: "start ref is refused at intake", raw: `{"profile":"build","start_ref":"main"}`,
			set: func(*fake) {}, code: 1, want: refusedAtIntake("start_ref is not supported"),
		},
		{
			name: "unknown mode is refused at intake", raw: `{"profile":"build","mode":"tui"}`, set: func(*fake) {},
			code: 1, want: refusedAtIntake("mode is not acp or headless"),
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
				lockErr: nil, claim: nil, reserve: nil, rescueErr: nil, harness: nil, files: nil,
				records: map[string]string{}, late: "", outcome: agent.Outcome{}, calls: nil, shims: false,
			}
			test.set(host)

			run := agent.Run{Records: host, Host: host, Setup: host, Rescue: host, Harness: nil}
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

// TestEndRecordMatchesPython compares the fields the Go run writes after a failed pull request
// lookup and a harness exit of 11 with the fields the Python run host writes for the same run.
func TestEndRecordMatchesPython(t *testing.T) {
	t.Parallel()

	raw, err := os.ReadFile("testdata/failed_lookup_harness_11.json")
	if err != nil {
		t.Fatal(err)
	}

	var want map[string]string

	err = json.Unmarshal(raw, &want)
	if err != nil {
		t.Fatal(err)
	}

	code := 11
	host := &fake{
		lockErr: nil, claim: nil, reserve: nil, rescueErr: nil, harness: &code, files: nil,
		records: map[string]string{}, late: "", calls: nil, shims: false,
		outcome: agent.Outcome{Branch: "agent/example", PR: agent.PRUnknown, Publication: "published"},
	}
	run := agent.Run{Records: host, Host: host, Setup: host, Rescue: host, Harness: host}

	_, _ = run.Execute(t.Context(), []byte(reqBuild))

	got := map[string]string{}
	for name := range want {
		got[name] = strings.TrimSpace(host.records[name])
	}

	if !maps.Equal(got, want) {
		t.Fatalf("records = %v\nwant      %v", got, want)
	}
}
