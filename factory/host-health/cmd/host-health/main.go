// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command host-health polls the host-health task queue.
package main

import (
	"context"
	"errors"
	"os"
	"os/signal"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/support/errs"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/hosthealth"
)

const exitUsage = 2

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := hosthealth.Run(ctx, os.Args[1:], os.Stdout, os.Stderr)

	code := errs.ExitCode(err).Int()
	if _, ok := errors.AsType[*hosthealth.UsageError](err); ok {
		code = exitUsage
	}

	stop()
	os.Exit(code)
}
