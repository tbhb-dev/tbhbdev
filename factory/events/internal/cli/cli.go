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
	"log/slog"
	"os"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/command"
	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/output"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/healthcheck"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/replay"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/serve"
	versioncmd "go.tbhb.dev/tbhbdev/factory/events/internal/cmd/version"
)

const (
	exitFailure = 1
	exitUsage   = 2

	listenEnv       = "TBHBDEV_EVENTS_LISTEN"
	defaultListen   = ":8080"
	repositoriesEnv = "TBHBDEV_EVENTS_REPOSITORIES"
)

// version is "dev" unless a release build stamps it as "<version>+<commit>".
var version = "dev"

var errUsage = errors.New("usage: tbhbdev-events serve|healthcheck|replay|version")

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

	var repositories string

	serveLeaf := listenCommand(ctx, "serve", "Run the event gateway", listen,
		func(ctx context.Context, address string) error {
			return serve.Run(ctx, address, repositories, getenv, slog.New(slog.NewTextHandler(stderr, nil)))
		})
	serveLeaf.Flags().StringVar(&repositories, "repositories", getenv(repositoriesEnv),
		"comma-separated owner/name patterns with * globs and ! exclusions (env: "+repositoriesEnv+")")
	root.AddCommand(
		serveLeaf,
		listenCommand(ctx, "healthcheck", "Request /healthz of a running serve", listen, healthcheck.Run),
		replayCommand(ctx, &writer, getenv),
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

// replayCommand returns the replay leaf. It writes through the writer the root selects before the leaf runs.
func replayCommand(ctx context.Context, writer *output.Writer, getenv func(string) string) *cobra.Command {
	var opts replay.Options

	var corpus, natsURL string

	leaf := new(cobra.Command)
	leaf.Use = "replay"
	leaf.Short = "Post the recorded corpus, signed, to an events service and compare what it stored"
	leaf.Long = "The environment gives the NATS user JWT and NKey seed (TBHBDEV_EVENTS_NATS_JWT, " +
		"TBHBDEV_EVENTS_NATS_SEED) and the signing key (TBHBDEV_EVENTS_REPLAY_KEY)."
	leaf.Args = cobra.NoArgs
	leaf.Flags().StringVar(&opts.Target, "target", "http://localhost"+defaultListen, "base URL of the events service")
	leaf.Flags().IntVar(&opts.Budget, "budget", envelope.MaxBody, "body size above which the service answers 413")
	leaf.Flags().StringVar(&corpus, "corpus", "", "directory of the recorded corpus with its manifest.json")
	leaf.Flags().StringVar(&natsURL, "nats-url", "", "NATS server that the service stores to")

	leaf.RunE = func(*cobra.Command, []string) error {
		jwt, seed := getenv("TBHBDEV_EVENTS_NATS_JWT"), getenv("TBHBDEV_EVENTS_NATS_SEED")

		latest, closeStore, err := replay.Connect(natsURL, jwt, seed)
		if err != nil {
			return fmt.Errorf("connect to the store: %w", err)
		}

		defer closeStore()

		opts.Secret, opts.Corpus, opts.Latest = []byte(getenv("TBHBDEV_EVENTS_REPLAY_KEY")), os.DirFS(corpus), latest

		return replay.Run(ctx, *writer, opts)
	}

	return leaf
}
