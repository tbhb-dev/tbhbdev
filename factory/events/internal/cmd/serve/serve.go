// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package serve is the serve leaf: it answers health until a signal drains it.
package serve

import (
	"context"
	"flag"
	"fmt"
	"io"

	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/httpserver"
)

// Run parses the serve flags and serves until ctx is canceled.
func Run(ctx context.Context, args []string, stderr io.Writer, defaultListen string) error {
	flags := flag.NewFlagSet("serve", flag.ContinueOnError)
	flags.SetOutput(stderr)

	listen := flags.String("listen", defaultListen, "address to listen on")

	err := flags.Parse(args)
	if err != nil {
		return fmt.Errorf("parse flags: %w", err)
	}

	err = httpserver.Serve(ctx, *listen)
	if err != nil {
		return fmt.Errorf("serve: %w", err)
	}

	return nil
}
