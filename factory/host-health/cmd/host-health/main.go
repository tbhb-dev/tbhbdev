// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command host-health polls the host-health task queues.
package main

import (
	"context"
	"errors"
	"os"
	"os/signal"
	"syscall"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/hosthealth"
)

const (
	exitFailure = 1
	exitUsage   = 2
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := hosthealth.Run(ctx, os.Args[1:], os.Stderr)

	stop()

	switch {
	case err == nil:
		os.Exit(0)
	case errors.Is(err, hosthealth.ErrUsage):
		os.Exit(exitUsage)
	default:
		os.Exit(exitFailure)
	}
}
