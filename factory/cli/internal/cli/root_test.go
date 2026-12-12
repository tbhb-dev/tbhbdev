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
	helpFlag    = "--help"
	badFlagArg  = "--does-not-exist"
	versionFlag = "--version"
	hookCmd     = "hook"
)

func run(ctx context.Context, t *testing.T, args []string) (int, string, string) {
	t.Helper()

	var stdout, stderr bytes.Buffer

	code := cli.Run(ctx, cli.Invocation{
		Args:        args,
		Stdin:       strings.NewReader(""),
		Stdout:      &stdout,
		Stderr:      &stderr,
		RunLog:      "",
		RunStampDir: "",
	}, nil)

	return code, stdout.String(), stderr.String()
}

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
			want: "unknown flag: --does-not-exist\n",
			stop: false,
		},
		{
			name: "unknown command before flag parsing",
			args: []string{"unknown", badFlagArg},
			code: 1,
			want: "unknown command \"unknown\" for \"tbhbdev-next\"\n",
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

			code, stdout, stderr := run(ctx, t, test.args)
			if code != test.code || stdout != "" || stderr != test.want {
				t.Errorf("exit = %d, stdout = %q, stderr = %q; want exit %d and stderr %q",
					code, stdout, stderr, test.code, test.want,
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
		Args:        []string{hookCmd, helpFlag, badFlagArg, "--", "arg1"},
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

	wantArgs := []string{helpFlag, badFlagArg, "--", "arg1"}
	if !slices.Equal(gotArgs, wantArgs) {
		t.Errorf("args = %q, want %q", gotArgs, wantArgs)
	}
}

func TestVersionOutput(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name string
		want string
		args []string
	}{
		{name: "view plain", args: []string{"version", "view", "--plain"}, want: "tbhbdev-next dev\n"},
		{
			name: "view json",
			args: []string{"version", "view", "--json"},
			want: "{\"commit\":\"\",\"schema_version\":1,\"version\":\"dev\"}\n",
		},
		{name: "flag", args: []string{versionFlag}, want: "tbhbdev-next version dev\n"},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			code, stdout, stderr := run(t.Context(), t, test.args)
			if code != 0 || stdout != test.want || stderr != "" {
				t.Errorf("exit = %d, stdout = %q, stderr = %q; want exit 0 and stdout %q",
					code, stdout, stderr, test.want,
				)
			}
		})
	}
}

func TestPlanCheckHelp(t *testing.T) {
	t.Parallel()

	code, stdout, stderr := run(t.Context(), t, []string{"plan", "check", helpFlag})
	if code != 0 || stderr != "" || !strings.Contains(stdout, "tbhbdev-next plan check STORE") {
		t.Errorf("exit = %d, stdout = %q, stderr = %q", code, stdout, stderr)
	}
}
