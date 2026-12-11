// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"maps"
	"slices"
	"strconv"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/agent"
)

const (
	reqBuild    = `{"profile":"build"}`
	harnessExit = 11
	stepClaim   = "claim"
	stepUnlock  = "unlock"
)

var errBoom = errors.New("boom")

//go:embed testdata/run_records/harness_11_failed_pr_lookup.json
var pythonRecord []byte

// fake records every call and write in order, so tests read the whole run.
type fake struct {
	lockErr   error
	claim     error
	reserve   error
	publish   error
	lookup    error
	harness   *int
	files     map[string]bool
	late      string
	published agent.Published
	pull      string
	calls     []string
	shims     bool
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

func (f *fake) Publish(_ context.Context, code int) (agent.Published, error) {
	f.calls = append(f.calls, "publish "+strconv.Itoa(code))

	return f.published, f.publish
}

func (f *fake) PullRequest(_ context.Context, branch string) (string, error) {
	f.calls = append(f.calls, "pull request "+branch)

	return f.pull, f.lookup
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

func admitted() []string { return steps(stepClaim, "lock", "write mode=acp", "sweep", "reserve") }

// finish is the end of a run, written after the log line.
func finish(producer, code string) []string {
	return steps("write phase=ended", "write exit_producer="+producer, "write exit_code="+code+"\n")
}

func setup() []string {
	return steps("write phase=check", "check", "write phase=workspace", "workspace")
}

func released() []string { return steps("release", stepUnlock) }

func noRunner() []string {
	return ran(
		steps("publish 202", "write publication=nothing to publish", "write log=no harness runner is attached\n"),
		finish(agent.ProducerWrapper, "202"), released(),
	)
}

// ended is a run that fails at admission, after the sweep and before any phase.
func ended(reason, code string) []string {
	return ran(
		admitted(), steps("write log=run refused: "+reason+"\n"),
		finish(agent.ProducerGate, code), steps(stepUnlock),
	)
}

// refusedAtIntake is a run that fails after the lock and before the sweep.
func refusedAtIntake(reason string) []string {
	return ran(
		steps(stepClaim, "lock", "write log=run refused: "+reason+"\n"),
		finish(agent.ProducerGate, "1"), steps(stepUnlock),
	)
}

func published(f *fake) { f.published = agent.Published{Branch: "", Result: "nothing to publish"} }

func completedCases() []executeCase {
	return []executeCase{
		{
			name: "no harness ends with 202 after every phase", raw: reqBuild, code: 202, set: published,
			want: ran(admitted(), setup(), steps("write phase=brief"), noRunner()),
		},
		{
			name: "shims built means no brief", raw: reqBuild, code: 202,
			set: func(f *fake) { published(f); f.shims = true },
			want: ran(admitted(), setup(), steps("write phase=shims", "shims"), noRunner()),
		},
		{
			name: "harness exit is the end record", raw: reqBuild, code: 0,
			set:  func(f *fake) { published(f); f.harness = new(int) },
			want: ran(
				admitted(), setup(),
				steps("write phase=brief", "harness", "publish 0", "write publication=nothing to publish"),
				finish(agent.ProducerHarness, "0"), released(),
			),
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
			name: "unknown mode is refused at intake", raw: `{"profile":"build","mode":"tui"}`,
			set: func(*fake) {}, code: 1, want: refusedAtIntake("mode is not supported"),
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
				lockErr: nil, claim: nil, reserve: nil, publish: nil, lookup: nil, harness: nil,
				files: nil, late: "", published: agent.Published{Branch: "", Result: ""},
				pull: "", calls: nil, shims: false,
			}
			test.set(host)

			run := agent.Run{Records: host, Host: host, Setup: host, Harness: nil, Rescue: host, Pulls: host}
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

// endRecord is what a run left in its own record files, last write per name.
func endRecord(calls []string) map[string]string {
	record := map[string]string{}

	for _, call := range calls {
		write, found := strings.CutPrefix(call, "write ")
		if !found {
			continue
		}

		name, text, _ := strings.Cut(write, "=")
		record[name] = strings.TrimSuffix(text, "\n")
	}

	return record
}

// harnessExited runs a build whose harness exits with harnessExit and rescue publishes a branch.
func harnessExited(t *testing.T, set func(*fake)) *fake {
	t.Helper()

	host := &fake{
		lockErr: nil, claim: nil, reserve: nil, publish: nil, lookup: nil, harness: new(int),
		files: nil, late: "", pull: "", calls: nil, shims: false,
		published: agent.Published{Branch: "agent/example", Result: "published"},
	}
	*host.harness = harnessExit
	set(host)

	run := agent.Run{Records: host, Host: host, Setup: host, Harness: host, Rescue: host, Pulls: host}

	code, err := run.Execute(t.Context(), []byte(reqBuild))
	if code != harnessExit || err == nil {
		t.Fatalf("Execute = %d, %v; want %d and an error", code, err, harnessExit)
	}

	publish := slices.Index(host.calls, "publish 11")
	end := slices.Index(host.calls, "write phase=ended")

	if publish < 0 || end < publish {
		t.Errorf("rescue must run before the end: %q", host.calls)
	}

	return host
}

func TestExecuteEndRecord(t *testing.T) {
	t.Parallel()

	tests := []struct {
		set  func(*fake)
		name string
		pr   string
	}{
		{name: "failed lookup is unknown", pr: agent.PRUnknown, set: func(f *fake) { f.lookup = errBoom }},
		{name: "no pull request is none", pr: agent.PRNone, set: func(*fake) {}},
		{name: "a pull request is its number", pr: "42", set: func(f *fake) { f.pull = "42" }},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			got := endRecord(harnessExited(t, test.set).calls)
			want := map[string]string{
				"phase": "ended", "exit_code": "11", "exit_producer": "harness", "branch": "agent/example",
				"pr": test.pr, "publication": "published", "mode": "acp", "log": "harness exited: 11",
			}

			if !maps.Equal(got, want) {
				t.Errorf("record = %v, want %v", got, want)
			}
		})
	}
}

// TestExecuteEndRecordMatchesPython reads the fixture the Python run host is held to.
func TestExecuteEndRecordMatchesPython(t *testing.T) {
	t.Parallel()

	var want map[string]string

	err := json.Unmarshal(pythonRecord, &want)
	if err != nil {
		t.Fatal(err)
	}

	got := endRecord(harnessExited(t, func(f *fake) { f.lookup = errBoom }).calls)

	for name, text := range want {
		if got[name] != text {
			t.Errorf("%s = %q, want %q", name, got[name], text)
		}
	}
}
