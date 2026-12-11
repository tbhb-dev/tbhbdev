// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command agent-capacity exports plan capacity metrics.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/cli"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := cli.Run(ctx, os.Args[1:])

	stop()
	os.Exit(code)
}
