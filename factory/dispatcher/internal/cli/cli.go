// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli binds dispatcher commands to the process and its adapters.
package cli

import (
	"context"
	"fmt"
	"io"
	"net/netip"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/command"
	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/output"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/adapters/httpserver"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/adapters/jetstream"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/cmd"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/cmd/parked"
)

// version is replaced by the release build's embed label.
var version = "dev"

// Run dispatches a command and returns its process exit status.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer, getenv func(string) string) int {
	streams := output.Streams{Stdout: stdout, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}
	env := map[string]string{"TBHBDEV_OUTPUT": getenv("TBHBDEV_OUTPUT")}

	writer, err := output.Resolve(nil, output.Plain, env, streams)
	if err != nil {
		return report(writer, err)
	}

	root := command.NewRoot(command.Options{
		Name:    "tbhbdev-dispatcher",
		Short:   "Run the dispatcher",
		Version: version,
		Load: func(_ *cobra.Command, modes []output.Mode) error {
			resolved, resolveErr := output.Resolve(modes, output.Plain, env, streams)
			if resolveErr != nil {
				return fmt.Errorf("select output: %w", resolveErr)
			}

			writer = resolved

			return nil
		},
	})
	root.SetArgs(args)
	root.SetOut(stdout)
	root.SetErr(stderr)

	run := func(ctx context.Context, address netip.AddrPort) error { return serve(ctx, address, getenv) }
	root.AddCommand(cmd.NewCmdServe(ctx, run), cmd.NewCmdHealthcheck(ctx, httpserver.Probe),
		cmd.NewCmdVersion(version, &writer), parked.NewCmd(ctx, jetstream.List, &writer))

	err = root.ExecuteContext(ctx)
	if err != nil {
		return report(writer, err)
	}

	return 0
}

func report(writer output.Writer, err error) int {
	writeErr := writer.Diagnostic(err)
	if writeErr != nil {
		return errs.ExitFailure.Int()
	}

	return errs.ExitCode(err).Int()
}
