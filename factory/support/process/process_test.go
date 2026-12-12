// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package process_test

import (
	"bytes"
	"context"
	"errors"
	"os/exec"
	"slices"
	"strings"
	"testing"
	"time"

	"go.opentelemetry.io/otel/trace"

	"go.tbhb.dev/tbhbdev/factory/support/process"
)

var _ error = (*exec.ExitError)(nil)

const shellPath = "/bin/sh"

func TestRunStreams(t *testing.T) {
	t.Parallel()

	const script = `IFS= read -r input; printf '%s\n' "$1" "$input" "$RUNNER_FIXTURE"; printf 'diagnostic\n' >&2`

	var stdout, stderr bytes.Buffer

	command := process.Command{
		Path:   shellPath,
		Args:   []string{"-c", script, "child", "literal $arg; *"},
		Env:    []string{"RUNNER_FIXTURE=child value"},
		Stdin:  strings.NewReader("input value\n"),
		Stdout: &stdout,
		Stderr: &stderr,
	}

	err := (process.Runner{}).Run(t.Context(), command)
	if err != nil {
		t.Fatal(err)
	}

	if got, want := stdout.String(), "literal $arg; *\ninput value\nchild value\n"; got != want {
		t.Errorf("stdout = %q, want %q", got, want)
	}

	if got, want := stderr.String(), "diagnostic\n"; got != want {
		t.Errorf("stderr = %q, want %q", got, want)
	}
}

func TestRunTraceParent(t *testing.T) {
	const (
		stale   = "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-00"
		active  = "00-01000000000000000000000000000000-0200000000000000-01"
		inspect = `printf '%s\n' "$TRACEPARENT" "$RUNNER_FIXTURE"`
	)

	var cfg trace.SpanContextConfig

	cfg.TraceID = trace.TraceID{1}
	cfg.SpanID = trace.SpanID{2}
	cfg.TraceFlags = trace.FlagsSampled
	span := trace.NewSpanContext(cfg)
	entries := []string{"TRACEPARENT=older", "RUNNER_FIXTURE=explicit", "TRACEPARENT=" + stale, "spare"}
	original := slices.Clone(entries)
	explicit := entries[:len(entries)-1]

	for _, testCase := range []struct {
		name     string
		want     string
		env      []string
		withSpan bool
	}{
		{name: "inherited", want: active + "\ninherited\n", env: nil, withSpan: true},
		{name: "explicit", want: active + "\nexplicit\n", env: explicit, withSpan: true},
		{name: "empty", want: active + "\n\n", env: []string{}, withSpan: true},
		{name: "inherited without span", want: stale + "\ninherited\n", env: nil, withSpan: false},
		{name: "explicit without span", want: stale + "\nexplicit\n", env: explicit, withSpan: false},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			t.Setenv("TRACEPARENT", stale)
			t.Setenv("RUNNER_FIXTURE", "inherited")

			ctx := t.Context()
			if testCase.withSpan {
				ctx = trace.ContextWithSpanContext(ctx, span)
			}

			var stdout bytes.Buffer

			command := process.Command{
				Path:   shellPath,
				Args:   []string{"-c", inspect},
				Env:    testCase.env,
				Stdin:  nil,
				Stdout: &stdout,
				Stderr: nil,
			}

			err := (process.Runner{}).Run(ctx, command)
			if err != nil {
				t.Fatal(err)
			}

			if got := stdout.String(); got != testCase.want {
				t.Errorf("child environment values = %q, want %q", got, testCase.want)
			}
		})
	}

	if !slices.Equal(entries, original) {
		t.Errorf("caller environment storage = %q, want %q", entries, original)
	}
}

func TestRunExitStatus(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct {
		name   string
		script string
		status int
	}{
		{name: "exit", script: "exit 17", status: 17},
		{name: "signal", script: `kill -TERM "$$"`, status: -1},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			command := process.Command{
				Path: shellPath, Args: []string{"-c", testCase.script}, Env: nil,
				Stdin: nil, Stdout: nil, Stderr: nil,
			}

			err := (process.Runner{}).Run(t.Context(), command)

			exit, ok := errors.AsType[*exec.ExitError](err)
			if !ok || exit.ExitCode() != testCase.status {
				t.Errorf("Run error = %v, want child status %d", err, testCase.status)
			}
		})
	}
}

func TestRunCancellation(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()

	command := process.Command{
		Path:   shellPath,
		Args:   []string{"-c", "printf ready; exec /bin/sleep 30"},
		Env:    nil,
		Stdin:  nil,
		Stdout: cancelWriter{cancel: cancel},
		Stderr: nil,
	}

	err := (process.Runner{}).Run(ctx, command)
	if !errors.Is(err, context.Canceled) {
		t.Errorf("Run error = %v, want context cancellation", err)
	}

	if _, ok := errors.AsType[*exec.ExitError](err); !ok {
		t.Errorf("Run error = %v, want child exit status", err)
	}
}

type cancelWriter struct {
	cancel context.CancelFunc
}

func (w cancelWriter) Write(p []byte) (int, error) {
	w.cancel()

	return len(p), nil
}

func TestRunDeadline(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()

	command := process.Command{
		Path: "/bin/sleep", Args: []string{"30"}, Env: nil,
		Stdin: nil, Stdout: nil, Stderr: nil,
	}

	err := (process.Runner{}).Run(ctx, command)
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Errorf("Run error = %v, want deadline exceeded", err)
	}
}
