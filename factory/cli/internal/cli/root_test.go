// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"io"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const (
	badFlagArg = "--does-not-exist"
	hookName   = "hook"
)

func TestRootFailures(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name string
		want string
		args []string
		code int
		stop bool
	}{
		{name: "canceled", args: []string{"--version", "--json"}, code: 2, want: "context canceled\n", stop: true},
		{
			name: "invalid flag",
			args: []string{badFlagArg},
			code: 1,
			want: "flag provided but not defined: -does-not-exist\n",
			stop: false,
		},
		{
			name: "unknown command before flag parsing",
			args: []string{"unknown", badFlagArg},
			code: 1,
			want: "unknown command \"unknown\"\n",
			stop: false,
		},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			ctx := t.Context()
			if test.stop {
				interrupted, cancel := context.WithCancel(ctx)
				cancel()

				ctx = interrupted
			}

			var stdout, stderr bytes.Buffer

			inv := cli.Invocation{
				Args:   test.args,
				Stdin:  strings.NewReader(""),
				Stdout: &stdout,
				Stderr: &stderr,
			}

			code := cli.Run(ctx, inv, nil)
			if code != test.code || stdout.Len() != 0 || stderr.String() != test.want {
				t.Errorf("exit = %d, stdout = %q, stderr = %q; want exit %d and stderr %q",
					code, &stdout, &stderr, test.code, test.want,
				)
			}
		})
	}
}

func TestCommandDispatchBeforeParsing(t *testing.T) {
	t.Parallel()

	var gotArgs []string

	var gotStdin string

	commands := map[string]cli.Command{
		hookName: func(_ context.Context, command cli.CommandInvocation) int {
			inv := command.Invocation
			gotArgs = inv.Args

			data, err := io.ReadAll(inv.Stdin)
			if err != nil {
				t.Fatal(err)
			}

			gotStdin = string(data)

			_, writeErr := io.WriteString(inv.Stdout, "ok\n")
			if writeErr != nil {
				t.Fatal(writeErr)
			}

			return 2
		},
	}

	var stdout, stderr bytes.Buffer

	inv := cli.Invocation{
		Args:   []string{hookName, "--help", badFlagArg, "--", "arg1"},
		Stdin:  strings.NewReader("fixed-input"),
		Stdout: &stdout,
		Stderr: &stderr,
	}

	code := cli.Run(t.Context(), inv, commands)
	if code != 2 {
		t.Fatalf("exit = %d, want 2 (stderr=%q)", code, stderr.String())
	}

	if stdout.String() != "ok\n" || stderr.Len() != 0 {
		t.Errorf("stdout = %q, stderr = %q; want stdout %q and empty stderr", stdout.String(), stderr.String(), "ok\n")
	}

	if gotStdin != "fixed-input" {
		t.Errorf("stdin = %q, want %q", gotStdin, "fixed-input")
	}

	wantArgs := []string{"--help", badFlagArg, "--", "arg1"}
	if len(gotArgs) != len(wantArgs) {
		t.Fatalf("args = %q, want %q", gotArgs, wantArgs)
	}

	for i := range wantArgs {
		if gotArgs[i] != wantArgs[i] {
			t.Errorf("args[%d] = %q, want %q", i, gotArgs[i], wantArgs[i])
		}
	}
}

func TestInstrumentObservesNamedCommands(t *testing.T) {
	t.Parallel()

	var seen []string

	observe := func(ctx context.Context, name string, run func(context.Context) int) int {
		seen = append(seen, name)

		return run(ctx)
	}
	commands := cli.Instrument(map[string]cli.Command{
		hookName: func(_ context.Context, command cli.CommandInvocation) int {
			inv := command.Invocation

			_, err := io.WriteString(inv.Stdout, strings.Join(inv.Args, " "))
			if err != nil {
				t.Error(err)
			}

			return 2
		},
	}, observe)

	var stdout, stderr bytes.Buffer

	inv := cli.Invocation{
		Args:   []string{hookName, "a", "b"},
		Stdin:  strings.NewReader(""),
		Stdout: &stdout,
		Stderr: &stderr,
	}
	if code := cli.Run(t.Context(), inv, commands); code != 2 || stdout.String() != "a b" {
		t.Errorf("exit = %d, stdout = %q", code, stdout.String())
	}

	inv.Args = []string{"unknown-SENTINEL"}
	if code := cli.Run(t.Context(), inv, commands); code != 1 {
		t.Errorf("unknown exit = %d, want 1", code)
	}

	if len(seen) != 1 || seen[0] != hookName {
		t.Errorf("observed = %q, want only the registered name", seen)
	}
}
