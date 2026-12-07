// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package output_test

import (
	"bytes"
	"errors"
	"fmt"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/x/errs"
	"go.tbhb.dev/tbhbdev/factory/x/output"
)

func TestResolvePrecedence(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name         string
		explicit     []output.Mode
		env          map[string]string
		agentDefault output.Mode
		want         output.Mode
	}{
		{name: "terminal", want: output.Human},
		{name: "unknown marker", env: map[string]string{"CODEX_HOME": "set"}, want: output.Human},
		{name: "empty markers", env: map[string]string{"AI_AGENT": "", "CLAUDECODE": ""}, want: output.Human},
		{name: "AI agent", env: map[string]string{"AI_AGENT": "1"}, agentDefault: output.JSON, want: output.JSON},
		{name: "Claude", env: map[string]string{"CLAUDECODE": "1"}, agentDefault: output.Plain, want: output.Plain},
		{
			name: "both markers", env: map[string]string{"AI_AGENT": "1", "CLAUDECODE": "1"},
			agentDefault: output.JSON, want: output.JSON,
		},
		{
			name: "environment over marker", env: map[string]string{"TBHBDEV_OUTPUT": "human", "AI_AGENT": "1"},
			agentDefault: output.JSON, want: output.Human,
		},
		{
			name: "matching explicit choices over invalid environment", explicit: []output.Mode{output.JSON, output.JSON},
			env: map[string]string{"TBHBDEV_OUTPUT": "invalid"}, want: output.JSON,
		},
		{
			name: "explicit plain over environment", explicit: []output.Mode{output.Plain},
			env: map[string]string{"TBHBDEV_OUTPUT": "json"}, want: output.Plain,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			writer, err := output.Resolve(tc.explicit, tc.agentDefault, tc.env, output.Streams{StdoutTTY: true})
			if err != nil || writer.Mode != tc.want {
				t.Fatalf("Resolve mode = %q, err = %v, want %q", writer.Mode, err, tc.want)
			}
		})
	}
}

func TestInvalidSelectorUsesPlainStderr(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name     string
		explicit []output.Mode
		env      map[string]string
		want     string
	}{
		{"conflict", []output.Mode{output.JSON, output.Plain}, nil, "conflicting output modes\n"},
		{"empty explicit", []output.Mode{""}, nil, "output mode must be json, plain, or human\n"},
		{"invalid environment", nil, map[string]string{"TBHBDEV_OUTPUT": "bad"},
			"TBHBDEV_OUTPUT must be json, plain, or human\n"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			var stdout, stderr bytes.Buffer
			writer, err := output.Resolve(tc.explicit, output.JSON, tc.env, output.Streams{
				Stdout: &stdout, Stderr: &stderr, StdoutTTY: true,
			})
			if err == nil || writer.Mode != output.Plain {
				t.Fatalf("Resolve mode = %q, err = %v, want plain with error", writer.Mode, err)
			}
			if writeErr := writer.Diagnostic(err); writeErr != nil {
				t.Fatal(writeErr)
			}
			if stdout.Len() != 0 || stderr.String() != tc.want {
				t.Fatalf("stdout = %q, stderr = %q, want empty stdout and %q", &stdout, &stderr, tc.want)
			}
		})
	}
}

func TestTerminalFeatures(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name         string
		explicit     []output.Mode
		env          map[string]string
		terminals    output.Streams
		wantMode     output.Mode
		wantFeatures [3]bool
	}{
		{"stdout only", nil, nil, output.Streams{StdoutTTY: true}, output.Human, [3]bool{true, false, false}},
		{"stderr only", nil, nil, output.Streams{StderrTTY: true}, output.Plain, [3]bool{}},
		{"prompt on stderr", []output.Mode{output.Human}, nil,
			output.Streams{StdinTTY: true, StderrTTY: true}, output.Human, [3]bool{false, true, true}},
		{"plain", []output.Mode{output.Plain}, nil, output.Streams{StdoutTTY: true}, output.Plain, [3]bool{}},
		{"json", []output.Mode{output.JSON}, nil, output.Streams{StdoutTTY: true}, output.JSON, [3]bool{}},
		{"agent", []output.Mode{output.Human}, map[string]string{"AI_AGENT": "1"},
			output.Streams{StdinTTY: true, StdoutTTY: true, StderrTTY: true}, output.Human, [3]bool{}},
		{"no color", nil, map[string]string{"NO_COLOR": "0"},
			output.Streams{StdinTTY: true, StdoutTTY: true, StderrTTY: true}, output.Human, [3]bool{false, false, true}},
		{"dumb terminal", nil, map[string]string{"TERM": "dumb"},
			output.Streams{StdinTTY: true, StdoutTTY: true, StderrTTY: true}, output.Human, [3]bool{}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			writer, err := output.Resolve(tc.explicit, output.JSON, tc.env, tc.terminals)
			features := [3]bool{writer.ColorStdout, writer.ColorStderr, writer.CanPrompt}
			if err != nil || writer.Mode != tc.wantMode || features != tc.wantFeatures {
				t.Fatalf("mode = %q, features = %v, err = %v; want %q and %v",
					writer.Mode, features, err, tc.wantMode, tc.wantFeatures)
			}
		})
	}
}

func TestResultAndProgressStreams(t *testing.T) {
	t.Parallel()

	cases := map[output.Mode]string{
		output.Human: "result\n",
		output.Plain: "result\n",
		output.JSON:  "{\"value\":\"result\"}\n",
	}
	for mode, want := range cases {
		t.Run(string(mode), func(t *testing.T) {
			t.Parallel()

			var stdout, stderr bytes.Buffer
			writer, err := output.Resolve([]output.Mode{mode}, output.JSON, nil, output.Streams{
				Stdout: &stdout, Stderr: &stderr,
			})
			if err != nil {
				t.Fatal(err)
			}
			if err := writer.Result("result\n\n", map[string]string{"value": "result"}); err != nil {
				t.Fatal(err)
			}
			if err := writer.Progress("working"); err != nil {
				t.Fatal(err)
			}
			if stdout.String() != want || stderr.String() != "working\n" {
				t.Fatalf("stdout = %q, stderr = %q, want %q and working", &stdout, &stderr, want)
			}
		})
	}
}

func TestDiagnosticRedactsAndUsesStderr(t *testing.T) {
	t.Parallel()

	for _, marker := range []string{"AI_AGENT", "CLAUDECODE"} {
		t.Run(marker, func(t *testing.T) {
			t.Parallel()

			var stdout, stderr bytes.Buffer
			writer, err := output.Resolve(nil, output.JSON, map[string]string{marker: "1"}, output.Streams{
				Stdout: &stdout, Stderr: &stderr,
			})
			if err != nil {
				t.Fatal(err)
			}
			if err := writer.Diagnostic(errors.New("read sentinel"), "sentinel"); err != nil {
				t.Fatal(err)
			}
			const want = "{\"code\":\"failure\",\"message\":\"read [redacted]\",\"hint\":\"\",\"exit_class\":1}\n"
			if stdout.Len() != 0 || stderr.String() != want {
				t.Fatalf("stdout = %q, stderr = %q, want empty stdout and %q", &stdout, &stderr, want)
			}
		})
	}
}

func TestStructuredDiagnostic(t *testing.T) {
	t.Parallel()

	var stderr bytes.Buffer
	writer, err := output.Resolve([]output.Mode{output.JSON}, output.Plain, nil, output.Streams{Stderr: &stderr})
	if err != nil {
		t.Fatal(err)
	}
	denial := &errs.Error{
		Code: "auth_required", Message: "expired token sentinel", Hint: "renew sentinel", ExitClass: errs.ExitAuth,
	}
	if err := writer.Diagnostic(fmt.Errorf("read failed: %w", denial), "sentinel"); err != nil {
		t.Fatal(err)
	}
	denial.Reported = true
	if err := writer.Diagnostic(fmt.Errorf("already wrote: %w", denial), "sentinel"); err != nil {
		t.Fatal(err)
	}
	const want = `{"code":"auth_required","message":"expired token [redacted]",` +
		`"hint":"renew [redacted]","exit_class":4}` + "\n"
	if stderr.String() != want {
		t.Fatalf("stderr = %q, want %q", &stderr, want)
	}
}
