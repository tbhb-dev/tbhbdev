// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command host-health polls the host-health task queue.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/hosthealth"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := hosthealth.Run(ctx, os.Args[1:], os.Stdout, os.Stderr)

	stop()
	os.Exit(code)
}
