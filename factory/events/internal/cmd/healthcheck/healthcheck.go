// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package healthcheck is the healthcheck leaf: it probes a running serve leaf.
package healthcheck

import (
	"context"
	"flag"
	"fmt"
	"io"

	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/httpserver"
)

// Run parses the healthcheck flags and fails unless the service answers /healthz.
func Run(ctx context.Context, args []string, stderr io.Writer, defaultListen string) error {
	flags := flag.NewFlagSet("healthcheck", flag.ContinueOnError)
	flags.SetOutput(stderr)

	listen := flags.String("listen", defaultListen, "address the service listens on")

	err := flags.Parse(args)
	if err != nil {
		return fmt.Errorf("parse flags: %w", err)
	}

	err = httpserver.Probe(ctx, *listen)
	if err != nil {
		return fmt.Errorf("healthcheck: %w", err)
	}

	return nil
}
