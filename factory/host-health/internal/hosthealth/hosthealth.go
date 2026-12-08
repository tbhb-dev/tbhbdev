// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package hosthealth runs the worker that polls the host-health task queues.
package hosthealth

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/exit"
)

const (
	// Namespace holds both task queues.
	Namespace = "host-health"
	// SharedQueue is polled by the workers of every host.
	SharedQueue = "host-health"
)

// HostQueue is the queue only the worker of host polls.
func HostQueue(host string) string { return SharedQueue + "-" + host }

var errUsage = errors.New("usage")

type config struct {
	address string
	host    string
}

func parse(args []string, stderr io.Writer) (config, error) {
	var cfg config

	flags := flag.NewFlagSet("host-health", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.host, "host", "", "name of this host, which picks the host queue")

	err := flags.Parse(args)
	if err != nil || flags.NArg() != 0 || cfg.host == "" {
		_, _ = fmt.Fprintln(stderr, "usage: host-health -host NAME [-address HOST:PORT]")

		return cfg, errUsage
	}

	return cfg, nil
}

// Run serves until ctx ends and returns the process exit code.
func Run(ctx context.Context, args []string, stderr io.Writer) int {
	cfg, err := parse(args, stderr)
	if err != nil {
		return exit.Usage
	}

	err = serve(ctx, cfg)
	if err != nil {
		logger := slog.New(slog.NewJSONHandler(stderr, nil))
		logger.ErrorContext(ctx, "serve failed", "error", err)

		return exit.Failure
	}

	return exit.OK
}
