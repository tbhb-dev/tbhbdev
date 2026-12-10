// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli binds the leaves to the process: it picks the leaf, reads the environment, and maps errors to exit codes.
package cli

import (
	"context"
	"fmt"
	"io"

	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/healthcheck"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/serve"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/version"
)

const (
	exitFailure = 1
	exitUsage   = 2

	listenEnv     = "TBHBDEV_EVENTS_LISTEN"
	defaultListen = ":8080"
)

// buildVersion is set at link time by the release build.
var buildVersion = "dev" //nolint:gochecknoglobals // Bazel x_defs needs a package variable.

// Run runs the leaf named by args[0] and returns the process exit code.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer, getenv func(string) string) int {
	if len(args) == 0 {
		_, _ = fmt.Fprintln(stderr, "usage: tbhbdev-events serve|healthcheck|version")

		return exitUsage
	}

	listen := getenv(listenEnv)
	if listen == "" {
		listen = defaultListen
	}

	var err error

	switch args[0] {
	case "serve":
		err = serve.Run(ctx, args[1:], stderr, listen)
	case "healthcheck":
		err = healthcheck.Run(ctx, args[1:], stderr, listen)
	case "version":
		err = version.Run(stdout, buildVersion)
	default:
		_, _ = fmt.Fprintf(stderr, "tbhbdev-events: unknown leaf %q\n", args[0])

		return exitUsage
	}

	if err != nil {
		_, _ = fmt.Fprintf(stderr, "tbhbdev-events %s: %v\n", args[0], err)

		return exitFailure
	}

	return 0
}
