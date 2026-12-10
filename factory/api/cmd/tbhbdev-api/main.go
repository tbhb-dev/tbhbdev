// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-api serves the factory API.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/api/internal/cli"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	exitClass := cli.Run(ctx, os.Args[1:], os.Stdout, os.Stderr)
	stop()
	os.Exit(exitClass.Int())
}
