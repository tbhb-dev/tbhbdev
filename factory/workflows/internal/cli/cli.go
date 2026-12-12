// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli binds the leaves to the process: it builds the shared command root, reads the environment,
// and maps errors to exit codes.
package cli

import (
	"context"
	"errors"
	"fmt"
	"io"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/command"
	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/output"

	servecmd "go.tbhb.dev/tbhbdev/factory/workflows/internal/cmd/serve"
	versioncmd "go.tbhb.dev/tbhbdev/factory/workflows/internal/cmd/version"
)

// exitUsage is the status for a usage error. The shared exit classes use 2 for interruption, so usage maps here.
const exitUsage = 2

const (
	listenEnv     = "TBHBDEV_WORKFLOWS_LISTEN"
	defaultListen = ":8080"
)

// version is "dev" unless a release build stamps it as "<version>+<commit>".
var version = "dev"

var errUsage = errors.New("usage: tbhbdev-workflows serve|version|version-check|build-worker")

// Run runs the leaf named by args[0] and returns the process exit code.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer, getenv func(string) string) int {
	streams := output.Streams{Stdout: stdout, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}

	env := outputEnv(getenv)

	writer, err := output.Resolve(nil, output.Plain, env, streams)
	if err != nil {
		return report(writer, err, errs.ExitCode(err).Int())
	}

	root := command.NewRoot(command.Options{
		Load: func(_ *cobra.Command, explicit []output.Mode) error {
			resolved, resolveErr := output.Resolve(explicit, output.Plain, env, streams)
			if resolveErr != nil {
				return fmt.Errorf("select output: %w", resolveErr)
			}

			writer = resolved

			return nil
		},
		Name:    "tbhbdev-workflows",
		Short:   "Run the workflows service",
		Version: version,
	})
	root.Args = func(_ *cobra.Command, args []string) error {
		if len(args) > 0 {
			return &errs.FlagError{Err: fmt.Errorf("unknown leaf %q: %w", args[0], errUsage)}
		}

		return nil
	}
	root.RunE = func(*cobra.Command, []string) error { return &errs.FlagError{Err: errUsage} }
	root.SetFlagErrorFunc(func(_ *cobra.Command, err error) error { return &errs.FlagError{Err: err} })
	root.SetArgs(args)
	root.SetOut(stdout)
	root.SetErr(stderr)

	listen := getenv(listenEnv)
	if listen == "" {
		listen = defaultListen
	}

	root.AddCommand(
		serveCommand(ctx, listen),
		versionCommand(&writer),
		versionCheckCommand(ctx),
		buildWorkerCommand(ctx),
	)

	err = root.ExecuteContext(ctx)
	if err == nil {
		return 0
	}

	code := errs.ExitCode(err).Int()
	if _, usage := errors.AsType[*errs.FlagError](err); usage {
		code = exitUsage
	}

	return report(writer, err, code)
}

// report writes err as a diagnostic and returns code, or the failure code when the diagnostic cannot be written.
func report(writer output.Writer, err error, code int) int {
	diagnosticErr := writer.Diagnostic(fmt.Errorf("tbhbdev-workflows: %w", err))
	if diagnosticErr != nil {
		return errs.ExitFailure.Int()
	}

	return code
}

// outputEnv returns the environment values that select the output mode.
func outputEnv(getenv func(string) string) map[string]string {
	env := make(map[string]string)

	for _, key := range []string{"TBHBDEV_OUTPUT", "AI_AGENT", "CLAUDECODE", "TERM", "NO_COLOR"} {
		env[key] = getenv(key)
	}

	return env
}

// versionCommand returns the version leaf. It writes through the writer the root selects before the leaf runs.
func versionCommand(writer *output.Writer) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = "version"
	leaf.Short = "Print the build version"
	leaf.Args = cobra.NoArgs
	leaf.RunE = func(*cobra.Command, []string) error {
		return versioncmd.Run(*writer, version)
	}

	return leaf
}

// serveCommand returns the serve leaf. It answers the HTTP version check until ctx is canceled.
func serveCommand(ctx context.Context, listen string) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = "serve"
	leaf.Short = "Answer the HTTP version check until a signal drains the service"
	leaf.Args = cobra.NoArgs

	address := leaf.Flags().String("listen", listen, "address of the service (env: "+listenEnv+")")
	leaf.RunE = func(*cobra.Command, []string) error {
		return servecmd.Run(ctx, *address, version)
	}

	return leaf
}
