// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-next is the Go command-line entry point.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"
	"time"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const flushTimeout = 2 * time.Second

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	// A malformed endpoint leaves the zero settings, which export nothing.
	var settings telemetry.Settings

	resolved, err := telemetry.Resolve(telemetry.Options{Getenv: os.Getenv, HomeDir: os.UserHomeDir, ManagedPath: ""})
	if err == nil {
		settings = resolved
	}

	exporter := telemetry.Exporter{Settings: settings, FlushTimeout: flushTimeout}
	code := cli.Run(ctx, cli.Invocation{
		Args:   os.Args[1:],
		Stdin:  os.Stdin,
		Stdout: os.Stdout,
		Stderr: os.Stderr,
	}, cli.Instrument(nil, exporter.Observe))

	stop()
	os.Exit(code)
}
