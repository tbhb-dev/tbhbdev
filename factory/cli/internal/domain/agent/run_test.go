// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent_test

import (
	"context"
	"errors"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/agent"
)

var errBoom = errors.New("boom")

// fake records every call and write in order, so tests read the whole run.
type fake struct {
	calls   []string
	files   map[string]bool
	lockErr error
	claim   error
	reserve error
	shims   bool
	late    string
	harness *int
}

func (f *fake) Exists(name string) bool { return f.files[name] }

func (f *fake) Write(name, text string) error {
	f.calls = append(f.calls, "write "+name+"="+text)

	return nil
}

func (f *fake) Claim() error {
	f.calls = append(f.calls, "claim")

	return f.claim
}

func (f *fake) Lock() (func(), error) {
	f.calls = append(f.calls, "lock")

	if f.late != "" {
		f.files = map[string]bool{f.late: true}
	}

	return func() { f.calls = append(f.calls, "unlock") }, f.lockErr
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

func TestExecute(t *testing.T) {
	t.Parallel()

	zero := 0
	full := []string{"claim", "lock", "sweep", "reserve"}

	cases := []struct {
		name  string
		raw   string
		set   func(*fake)
		want  []string
		code  int
	}{
		{
			name: "no harness ends with 202 after every phase",
			raw:  `{"profile":"build"}`,
			set:  func(*fake) {},
			want: append(slices.Clone(full), "write phase=check", "check", "write phase=workspace", "workspace",
				"write phase=brief", "write log=no harness runner is attached\n",
				"write exit_code=202\n", "release", "unlock"),
			code: 202,
		},
		{
			name: "shims built means no brief",
			raw:  `{"profile":"build"}`,
			set:  func(f *fake) { f.shims = true },
			want: append(slices.Clone(full), "write phase=check", "check", "write phase=workspace", "workspace",
				"write phase=shims", "shims", "write log=no harness runner is attached\n",
				"write exit_code=202\n", "release", "unlock"),
			code: 202,
		},
		{
			name: "harness exit is the end record",
			raw:  `{"profile":"build"}`,
			set:  func(f *fake) { f.harness = &zero },
			want: append(slices.Clone(full), "write phase=check", "check", "write phase=workspace", "workspace",
				"write phase=brief", "harness", "write exit_code=0\n", "release", "unlock"),
			code: 0,
		},
		{
			name: "full host is refused with 200 after the sweep",
			raw:  `{"profile":"build"}`,
			set:  func(f *fake) { f.reserve = agent.ErrSlotFull },
			want: append(slices.Clone(full), "write log=run refused: no agent slot available\n",
				"write exit_code=200\n", "unlock"),
			code: 200,
		},
		{
			name: "review reserve is 201",
			raw:  `{"profile":"build"}`,
			set:  func(f *fake) { f.reserve = agent.ErrReviewReserve },
			want: append(slices.Clone(full), "write log=run refused: slot reserved for reviews\n",
				"write exit_code=201\n", "unlock"),
			code: 201,
		},
		{
			name: "review profile is refused at intake",
			raw:  `{"profile":"review"}`,
			set:  func(*fake) {},
			want: []string{
				"claim", "lock", "write log=run refused: review profile is not supported\n",
				"write exit_code=1\n", "unlock",
			},
			code: 1,
		},
		{
			name: "start ref is refused at intake",
			raw:  `{"profile":"build","start_ref":"main"}`,
			set:  func(*fake) {},
			want: []string{
				"claim", "lock", "write log=run refused: start_ref is not supported\n",
				"write exit_code=1\n", "unlock",
			},
			code: 1,
		},
		{
			name: "duplicate run writes nothing",
			raw:  `{"profile":"build"}`,
			set:  func(f *fake) { f.files = map[string]bool{"exit_code": true} },
			want: nil,
			code: 1,
		},
		{
			name: "claim failure writes nothing",
			raw:  `{"profile":"build"}`,
			set:  func(f *fake) { f.claim = errBoom },
			want: []string{"claim"},
			code: 1,
		},
		{
			name: "lock failure writes nothing",
			raw:  `{"profile":"build"}`,
			set:  func(f *fake) { f.lockErr = errBoom },
			want: []string{"claim", "lock"},
			code: 1,
		},
		{
			name: "run started while waiting for the lock writes nothing",
			raw:  `{"profile":"build"}`,
			set:  func(f *fake) { f.late = "pgid" },
			want: []string{"claim", "lock", "unlock"},
			code: 1,
		},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			host := &fake{files: nil, harness: nil}
			test.set(host)

			run := agent.Run{Records: host, Host: host, Harness: nil}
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
