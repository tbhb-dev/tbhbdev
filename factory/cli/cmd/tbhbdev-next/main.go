// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-next is the Go command-line entry point.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/guard"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := cli.Run(ctx, cli.Invocation{
		Args:        os.Args[1:],
		Stdin:       os.Stdin,
		Stdout:      os.Stdout,
		Stderr:      os.Stderr,
		RunLog:      os.Getenv("TBHBDEV_RUN_LOG"),
		RunStampDir: os.Getenv("TBHBDEV_RUN_STAMP_DIR"),
	}, map[string]cli.Command{
		"hook": func(_ context.Context, call cli.CommandInvocation) int {
			inv := call.Invocation

			return guard.Run(inv.Args, inv.Stdin, inv.Stdout, inv.Stderr)
		},
	})

	stop()
	os.Exit(code)
}
