// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command github-metrics runs the webhook receiver, queue worker and optional reconciler. The settings
// it reads are listed in the cli package.
//
// With -healthcheck the command probes the local health endpoint and exits
// 0 or 1, so a container health check works in an image that has no shell.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/cli"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := cli.Run(ctx, os.Args[1:], os.Getenv, os.Stdout, os.Stderr)

	stop()
	os.Exit(code)
}
