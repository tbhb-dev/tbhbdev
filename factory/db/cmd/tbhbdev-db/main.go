// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-db migrates and checks the factory database.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/db/internal/cli"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := cli.Run(ctx, os.Args[1:], os.Stdout, os.Stderr, os.Getenv)

	stop()
	os.Exit(code)
}
