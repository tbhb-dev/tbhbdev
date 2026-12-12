// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package output_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"testing"

	"pgregory.net/rapid"

	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/output"
)

const (
	agentEnv  = "AI_AGENT"
	claudeEnv = "CLAUDECODE"
	modeEnv   = "TBHBDEV_OUTPUT"
)

var errRead = errors.New("read sentinel")

func TestResolvePrecedence(t *testing.T) {
	t.Parallel()

	cases := []struct {
		env          map[string]string
		name         string
		agentDefault output.Mode
		want         output.Mode
		explicit     []output.Mode
	}{
		{nil, "terminal", "", output.Human, nil},
		{map[string]string{"CODEX_HOME": "set"}, "unknown marker", "", output.Human, nil},
		{map[string]string{agentEnv: "", claudeEnv: ""}, "empty markers", "", output.Human, nil},
		{map[string]string{agentEnv: "1"}, "AI agent", output.JSON, output.JSON, nil},
		{map[string]string{claudeEnv: "1"}, "Claude", output.Plain, output.Plain, nil},
		{map[string]string{agentEnv: "1", claudeEnv: "1"}, "both markers", output.JSON, output.JSON, nil},
		{map[string]string{modeEnv: "human", agentEnv: "1"}, "environment over marker", output.JSON, output.Human, nil},
		{map[string]string{modeEnv: "bad"}, "matching flags", "", output.JSON, []output.Mode{output.JSON, output.JSON}},
		{map[string]string{modeEnv: "json"}, "flag over environment", "", output.Plain, []output.Mode{output.Plain}},
	}
	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			var streams output.Streams

			streams.StdoutTTY = true

			writer, err := output.Resolve(testCase.explicit, testCase.agentDefault, testCase.env, streams)
			if err != nil || writer.Mode != testCase.want {
				t.Fatalf("Resolve mode = %q, err = %v, want %q", writer.Mode, err, testCase.want)
			}
		})
	}
}

func TestInvalidSelectorUsesPlainStderr(t *testing.T) {
	t.Parallel()

	cases := []struct {
		env      map[string]string
		name     string
		want     string
		explicit []output.Mode
	}{
		{nil, "conflict", "conflicting output modes\n", []output.Mode{output.JSON, output.Plain}},
		{nil, "empty explicit", "output mode must be json, plain, or human\n", []output.Mode{""}},
		{map[string]string{modeEnv: "bad"}, "invalid environment", modeEnv + " must be json, plain, or human\n", nil},
	}
	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			var stdout, stderr bytes.Buffer

			streams := output.Streams{
				Stdout: &stdout, Stderr: &stderr, StdinTTY: false, StdoutTTY: true, StderrTTY: false,
			}

			writer, err := output.Resolve(testCase.explicit, output.JSON, testCase.env, streams)
			if err == nil || writer.Mode != output.Plain {
				t.Fatalf("Resolve mode = %q, err = %v, want plain with error", writer.Mode, err)
			}

			writeErr := writer.Diagnostic(err)
			if writeErr != nil {
				t.Fatal(writeErr)
			}

			if stdout.Len() != 0 || stderr.String() != testCase.want {
				t.Fatalf("stdout = %q, stderr = %q, want empty stdout and %q", &stdout, &stderr, testCase.want)
			}
		})
	}
}

func TestTerminalFeatures(t *testing.T) {
	t.Parallel()

	cases := []struct {
		env          map[string]string
		name         string
		wantMode     output.Mode
		explicit     []output.Mode
		terminals    [3]bool
		wantFeatures [3]bool
	}{
		{nil, "stdout only", output.Human, nil, [3]bool{false, true, false}, [3]bool{true, false, false}},
		{nil, "stderr only", output.Plain, nil, [3]bool{false, false, true}, [3]bool{}},
		{
			nil, "prompt on stderr", output.Human,
			[]output.Mode{output.Human},
			[3]bool{true, false, true},
			[3]bool{false, true, true},
		},
		{nil, "plain", output.Plain, []output.Mode{output.Plain}, [3]bool{false, true, false}, [3]bool{}},
		{nil, "json", output.JSON, []output.Mode{output.JSON}, [3]bool{false, true, false}, [3]bool{}},
		{
			map[string]string{agentEnv: "1"},
			"agent", output.Human,
			[]output.Mode{output.Human},
			[3]bool{true, true, true},
			[3]bool{},
		},
		{
			map[string]string{"NO_COLOR": "0"},
			"no color", output.Human, nil,
			[3]bool{true, true, true},
			[3]bool{false, false, true},
		},
		{map[string]string{"TERM": "dumb"}, "dumb terminal", output.Human, nil, [3]bool{true, true, true}, [3]bool{}},
	}
	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			streams := output.Streams{
				Stdout: nil, Stderr: nil,
				StdinTTY: testCase.terminals[0], StdoutTTY: testCase.terminals[1], StderrTTY: testCase.terminals[2],
			}
			writer, err := output.Resolve(testCase.explicit, output.JSON, testCase.env, streams)
			features := [3]bool{writer.ColorStdout, writer.ColorStderr, writer.CanPrompt}

			if err != nil || writer.Mode != testCase.wantMode || features != testCase.wantFeatures {
				t.Fatalf("Resolve = %q, %v, %v; want %q and %v", writer.Mode, features, err,
					testCase.wantMode, testCase.wantFeatures)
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
				Stdout: &stdout, Stderr: &stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false,
			})
			if err != nil {
				t.Fatal(err)
			}

			err = writer.Result("result\n\n", map[string]string{"value": "result"})
			if err != nil {
				t.Fatal(err)
			}

			err = writer.Progress("working")
			if err != nil {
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

	for _, marker := range []string{agentEnv, claudeEnv} {
		t.Run(marker, func(t *testing.T) {
			t.Parallel()

			var stdout, stderr bytes.Buffer

			writer, err := output.Resolve(nil, output.JSON, map[string]string{marker: "1"}, output.Streams{
				Stdout: &stdout, Stderr: &stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false,
			})
			if err != nil {
				t.Fatal(err)
			}

			err = writer.Diagnostic(errRead, "sentinel")
			if err != nil {
				t.Fatal(err)
			}

			const want = "{\"code\":\"failure\",\"exit_class\":1,\"hint\":\"\",\"message\":\"read [redacted]\"}\n"
			if stdout.Len() != 0 || stderr.String() != want {
				t.Fatalf("stdout = %q, stderr = %q, want empty stdout and %q", &stdout, &stderr, want)
			}
		})
	}
}

func TestStructuredDiagnostic(t *testing.T) {
	t.Parallel()

	var stderr bytes.Buffer

	streams := output.Streams{Stdout: nil, Stderr: &stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}

	writer, err := output.Resolve([]output.Mode{output.JSON}, output.Plain, nil, streams)
	if err != nil {
		t.Fatal(err)
	}

	denial := &errs.Error{
		Cause: nil, Code: "auth_required", Message: "expired token sentinel", Hint: "renew sentinel",
		ExitClass: errs.ExitAuth, Reported: false,
	}

	err = writer.Diagnostic(fmt.Errorf("read failed: %w", denial), "sentinel")
	if err != nil {
		t.Fatal(err)
	}

	denial.Reported = true

	err = writer.Diagnostic(fmt.Errorf("already wrote: %w", denial), "sentinel")
	if err != nil {
		t.Fatal(err)
	}

	const want = `{"code":"auth_required","exit_class":4,` +
		`"hint":"renew [redacted]","message":"expired token [redacted]"}` + "\n"
	if stderr.String() != want {
		t.Fatalf("stderr = %q, want %q", &stderr, want)
	}
}

func TestRenderEveryKindAndModeKeepsSecretOffBothStreams(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(draw *rapid.T) {
		mode := rapid.SampledFrom([]output.Mode{output.Human, output.Plain, output.JSON}).Draw(draw, "mode")
		class := rapid.SampledFrom([]errs.ExitClass{
			errs.ExitFailure, errs.ExitInterrupted, errs.ExitRefused, errs.ExitAuth, errs.ExitUsage, errs.ExitStaleNote,
		}).Draw(draw, "class")
		secret := "planted-" + rapid.StringMatching(`[A-Za-z0-9]{8,24}`).Draw(draw, "secret")
		viaKind := rapid.Bool().Draw(draw, "structured")

		failure := fmt.Errorf("read %s failed: %w", secret, errRead)
		if viaKind {
			failure = fmt.Errorf("wrapped: %w", &errs.Error{
				Cause: errRead, Code: "kind", Message: "message " + secret, Hint: "hint " + secret,
				ExitClass: class, Reported: false,
			})
		}

		var stdout, stderr bytes.Buffer

		var streams output.Streams

		streams.Stdout, streams.Stderr = &stdout, &stderr

		writer, err := output.Resolve([]output.Mode{mode}, output.JSON, nil, streams)
		if err != nil {
			draw.Fatal(err)
		}

		err = errors.Join(
			writer.Result("result", map[string]string{"value": "result"}),
			writer.Progress("working"),
			writer.Diagnostic(failure, secret),
		)
		if err != nil {
			draw.Fatal(err)
		}

		if strings.Contains(stdout.String(), secret) || strings.Contains(stderr.String(), secret) {
			draw.Fatalf("secret leaked: stdout = %q, stderr = %q", &stdout, &stderr)
		}

		if mode != output.JSON {
			return
		}

		var result map[string]string

		diagnostic := map[string]any{}
		lines := strings.Split(strings.TrimSpace(stderr.String()), "\n")

		if json.Unmarshal(stdout.Bytes(), &result) != nil ||
			json.Unmarshal([]byte(lines[len(lines)-1]), &diagnostic) != nil {
			draw.Fatalf("JSON did not parse: stdout = %q, stderr = %q", &stdout, &stderr)
		}
	})
}

type failWriter struct{}

func (failWriter) Write([]byte) (int, error) { return 0, errRead }

func TestLinefAppendsNewlineAndDropsWriteError(t *testing.T) {
	t.Parallel()

	var buf bytes.Buffer

	output.Linef(&buf, "%s: code=%d", "run", 7)

	if got, want := buf.String(), "run: code=7\n"; got != want {
		t.Fatalf("Linef wrote %q, want %q", got, want)
	}

	output.Linef(failWriter{}, "lost %s", "line")
}
