// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-bff-ios serves the iOS frontend backend.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/bff/internal/cli"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	exitCode := cli.RunIOS(ctx, os.Getenv, os.Stderr)
	stop()
	os.Exit(exitCode)
}
