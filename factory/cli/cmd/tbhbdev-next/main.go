// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-next is the Go command-line entry point.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	exporter := telemetry.NewExporter()
	code := cli.Run(ctx, cli.Invocation{
		Args:        os.Args[1:],
		Stdin:       os.Stdin,
		Stdout:      os.Stdout,
		Stderr:      os.Stderr,
		RunLog:      os.Getenv("TBHBDEV_RUN_LOG"),
		RunStampDir: os.Getenv("TBHBDEV_RUN_STAMP_DIR"),
	}, cli.Instrument(nil, exporter.Observe))

	stop()
	os.Exit(code)
}
