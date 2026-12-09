// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package processtest_test

import (
	"bytes"
	"context"
	"errors"
	"slices"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/process"
	"go.tbhb.dev/tbhbdev/factory/support/process/processtest"
)

const fixtureEnv = "VALUE=one"

func TestRunnerRecordsCalls(t *testing.T) {
	t.Parallel()

	var runner processtest.Runner

	var stdout, stderr bytes.Buffer

	stdin := strings.NewReader("input")
	command := process.Command{
		Path:   "first-child",
		Args:   []string{"two words", "*"},
		Env:    []string{fixtureEnv},
		Stdin:  stdin,
		Stdout: &stdout,
		Stderr: &stderr,
	}

	err := runner.Run(t.Context(), command)
	if err != nil {
		t.Fatal(err)
	}

	calls := runner.Calls()
	if len(calls) != 1 {
		t.Fatalf("recorded %d calls, want 1", len(calls))
	}

	call := calls[0]
	if call.Path != command.Path || !slices.Equal(call.Args, command.Args) || !slices.Equal(call.Env, command.Env) {
		t.Errorf("recorded command = %+v, want %+v", call, command)
	}

	if call.Stdin != stdin || call.Stdout != &stdout || call.Stderr != &stderr {
		t.Error("recorded streams differ from the supplied bindings")
	}
}

func TestRunnerSnapshotsArgumentsAndEnvironment(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	cancel()

	var runner processtest.Runner

	command := process.Command{
		Path: "child", Args: []string{"argument"}, Env: []string{fixtureEnv},
		Stdin: nil, Stdout: nil, Stderr: nil,
	}

	err := runner.Run(ctx, command)
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("Run error = %v, want context cancellation", err)
	}

	command.Args[0] = "changed argument"
	command.Env[0] = "VALUE=two"

	snapshot := runner.Calls()[0]
	snapshot.Args[0] = "changed again"
	snapshot.Env[0] = "VALUE=three"

	call := runner.Calls()[0]
	if call.Args[0] != "argument" || call.Env[0] != fixtureEnv {
		t.Errorf("recorded arguments and environment changed to %q, %q", call.Args, call.Env)
	}
}
