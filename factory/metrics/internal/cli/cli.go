// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli wires tbhbdev-metrics: it parses the invocation, loads the registered settings, builds the
// adapters and runs the webhook receiver, queue worker and optional reconciler until a signal drains them.
//
// Settings load once, through the registered bindings in [LoadSettings], before the service listens.
//
// LISTEN_ADDR is the listen address and defaults to :8080. The health check probes that address, or
// loopback when its host is a wildcard.
//
// WEBHOOK_SECRET_FILE names a file that contains the App's webhook secret.
//
// STORE_FILE names the store file for the webhook queue and dedupe table. RECONCILE_FLOOR_RESET=1
// resets the repair floor.
//
// OTEL_EXPORTER_OTLP_ENDPOINT opts in to metric and log export. Each log
// record goes to standard output as JSON and to the collector as an OTLP log. OTEL_SDK_DISABLED can
// disable export, and TBHB_TELEMETRY_ALLOW_HOSTS allows non-loopback collectors.
// Reconciliation requires enabled metric export.
//
// GITHUB_APP_ID and GITHUB_INSTALLATION_ID are positive integers that identify
// the GitHub App and its installation. GITHUB_APP_KEY_FILE names the App's
// private key file. Set all three to configure reconciliation.
// GITHUB_API_URL is the GitHub API base and defaults to https://api.github.com.
//
// TBHBDEV_GITHUB_METRICS_REPOSITORIES and the --repositories flag, which
// overrides it, list the repositories the service acts on, in the shared
// repofilter syntax. The webhook receiver, the reconcile walk and the CI
// backfill ignore every other repository. An unset, empty or invalid list
// stops the service from starting.
package cli

import (
	"context"
	"errors"
	"flag"
	"io"

	"go.tbhb.dev/tbhbdev/factory/support/output"
)

const (
	version   = "0.0.0-dev"
	exitUsage = 2
)

// Run parses args, loads the settings from getenv and runs the service, or with -healthcheck probes the
// local health endpoint. It returns the process exit code.
func Run(ctx context.Context, args []string, getenv func(string) string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("tbhbdev-metrics", flag.ContinueOnError)
	flags.SetOutput(stderr)

	healthcheck := flags.Bool("healthcheck", false, "probe the health endpoint and exit")
	flags.String("repositories", "",
		"comma-separated owner/name patterns with * globs and ! exclusions (env: "+RepositoriesEnv+")")

	err := flags.Parse(args)
	if err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}

		return exitUsage
	}

	changed := make(map[string]any)

	flags.Visit(func(set *flag.Flag) { changed[set.Name] = set.Value.String() })

	get, err := readValues(getenv, changed)
	if err != nil {
		return failed(stderr, err)
	}

	if *healthcheck {
		return runHealthcheck(ctx, get(listenEnv), stderr)
	}

	settings, err := parseSettings(get)
	if err != nil {
		return failed(stderr, err)
	}

	if serveService(ctx, settings, version, stdout) != nil {
		return 1
	}

	return 0
}

// failed writes err as a diagnostic and returns the failure exit code.
func failed(stderr io.Writer, err error) int {
	streams := output.Streams{Stdout: io.Discard, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}

	writer, resolveErr := output.Resolve(nil, output.Plain, nil, streams)
	if resolveErr != nil {
		return 1
	}

	diagErr := writer.Diagnostic(err)
	if diagErr != nil {
		return 1
	}

	return 1
}
