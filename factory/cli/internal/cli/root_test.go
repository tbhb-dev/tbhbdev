// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"io"
	"slices"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const (
	badFlagArg  = "--does-not-exist"
	versionFlag = "--version"
	hookCmd     = "hook"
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
		{name: "canceled", args: []string{versionFlag, "--json"}, code: 2, want: "context canceled\n", stop: true},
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
				Args:        test.args,
				Stdin:       strings.NewReader(""),
				Stdout:      &stdout,
				Stderr:      &stderr,
				RunLog:      "",
				RunStampDir: "",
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
		hookCmd: func(_ context.Context, command cli.CommandInvocation) int {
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
		Args:        []string{hookCmd, "--help", badFlagArg, "--", "arg1"},
		Stdin:       strings.NewReader("fixed-input"),
		Stdout:      &stdout,
		Stderr:      &stderr,
		RunLog:      "",
		RunStampDir: "",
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
	if !slices.Equal(gotArgs, wantArgs) {
		t.Errorf("args = %q, want %q", gotArgs, wantArgs)
	}
}

func TestInstrumentObservesNamedCommands(t *testing.T) {
	t.Parallel()

	var seen []string

	observe := func(ctx context.Context, name string, run func(context.Context) int) int {
		seen = append(seen, name)

		return run(ctx)
	}
	name := "probe"
	commands := cli.Instrument(map[string]cli.Command{
		name: func(context.Context, cli.CommandInvocation) int { return 2 },
	}, observe)

	inv := cli.Invocation{
		Args:        []string{name},
		Stdin:       strings.NewReader(""),
		Stdout:      io.Discard,
		Stderr:      io.Discard,
		RunLog:      "",
		RunStampDir: "",
	}
	if code := cli.Run(t.Context(), inv, commands); code != 2 {
		t.Errorf("exit = %d, want 2", code)
	}

	inv.Args = []string{"unknown-SENTINEL"}
	if code := cli.Run(t.Context(), inv, commands); code != 1 {
		t.Errorf("unknown exit = %d, want 1", code)
	}

	if len(seen) != 1 || seen[0] != name {
		t.Errorf("observed = %q, want only the registered name", seen)
	}
}
