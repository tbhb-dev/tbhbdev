// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command host-health polls the host-health task queues.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/hosthealth"
)

func main() {
	os.Exit(run())
}

// run serves until a stop signal and returns the process exit code.
func run() int {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	return hosthealth.Run(ctx, os.Args[1:], os.Stderr)
}
