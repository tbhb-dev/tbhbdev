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

	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/healthcheck"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/serve"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/tail"
	versioncmd "go.tbhb.dev/tbhbdev/factory/events/internal/cmd/version"
)

const (
	exitFailure = 1
	exitUsage   = 2

	listenEnv     = "TBHBDEV_EVENTS_LISTEN"
	defaultListen = ":8080"

	natsURLEnv   = "TBHBDEV_EVENTS_NATS_URL"
	natsCredsEnv = "TBHBDEV_EVENTS_NATS_CREDS"
)

// version is "dev" unless a release build stamps it as "<version>+<commit>".
var version = "dev"

var errUsage = errors.New("usage: tbhbdev-events serve|healthcheck|tail|version")

// Run runs the leaf named by args[0] and returns the process exit code.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer, getenv func(string) string) int {
	listen := getenv(listenEnv)
	if listen == "" {
		listen = defaultListen
	}

	streams := output.Streams{Stdout: stdout, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}

	env := outputEnv(getenv)

	writer, err := output.Resolve(nil, output.Plain, env, streams)
	if err != nil {
		return report(writer, err, exitFailure)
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
		Name:    "tbhbdev-events",
		Short:   "Run the events service",
		Version: version,
	})
	root.Args = func(_ *cobra.Command, args []string) error {
		if len(args) > 0 {
			return fmt.Errorf("unknown leaf %q: %w", args[0], errUsage)
		}

		return nil
	}
	root.RunE = func(*cobra.Command, []string) error { return errUsage }
	root.SetFlagErrorFunc(func(_ *cobra.Command, err error) error { return &errs.FlagError{Err: err} })
	root.SetArgs(args)
	root.SetOut(stdout)
	root.SetErr(stderr)
	root.AddCommand(
		listenCommand(ctx, "serve", "Answer health until a signal drains the service", listen, serve.Run),
		listenCommand(ctx, "healthcheck", "Request /healthz of a running serve", listen, healthcheck.Run),
		tailCommand(ctx, &writer, getenv),
		versionCommand(&writer),
	)

	err = root.ExecuteContext(ctx)
	if err == nil {
		return 0
	}

	code := errs.ExitCode(err).Int()
	if errors.Is(err, errUsage) {
		code = exitUsage
	}

	return report(writer, err, code)
}

// report writes err as a diagnostic and returns code, or the failure code when the diagnostic cannot be written.
func report(writer output.Writer, err error, code int) int {
	diagnosticErr := writer.Diagnostic(fmt.Errorf("tbhbdev-events: %w", err))
	if diagnosticErr != nil {
		return exitFailure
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

// listenCommand returns a leaf that takes the --listen address and calls run with it.
func listenCommand(
	ctx context.Context,
	use, short, listen string,
	run func(ctx context.Context, listen string) error,
) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = use
	leaf.Short = short
	leaf.Args = cobra.NoArgs

	address := leaf.Flags().String("listen", listen, "address of the service")
	leaf.RunE = func(*cobra.Command, []string) error {
		return run(ctx, *address)
	}

	return leaf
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

// tailCommand returns the tail leaf. It reads as the reader user whose credentials file --creds names.
func tailCommand(ctx context.Context, writer *output.Writer, getenv func(string) string) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = "tail"
	leaf.Short = "Print the headers of the stored events"
	leaf.Args = cobra.NoArgs

	var options tail.Options

	flags := leaf.Flags()
	flags.StringVar(&options.URL, "server", getenv(natsURLEnv), "NATS server URL")
	flags.StringVar(&options.Creds, "creds", getenv(natsCredsEnv), "credentials file of the reader user")
	flags.StringVar(&options.Provider, "provider", "", "only events of this provider")
	flags.StringVar(&options.Event, "event", "", "only events of this name")
	flags.StringVar(&options.From, "from", "", "first stream sequence or RFC 3339 time to print")
	flags.BoolVar(&options.Follow, "follow", false, "keep printing new events")

	leaf.RunE = func(*cobra.Command, []string) error {
		return tail.Run(ctx, *writer, options)
	}

	return leaf
}
