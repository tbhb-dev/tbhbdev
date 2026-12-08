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
	"time"
)

const (
	// Namespace holds the task queues.
	Namespace = "host-health"
	// SharedQueue is polled by the workers of every host.
	SharedQueue = "host-health"
	// stopTimeout bounds how long a worker drains its tasks, which keeps a
	// stop signal's drain inside 30 seconds.
	stopTimeout  = 25 * time.Second
	defaultRetry = 5 * time.Second
)

// ErrUsage reports a missing or invalid flag.
var ErrUsage = errors.New("usage")

type config struct {
	address string
	host    string
	tlsDir  string
	tlsName string
	retry   time.Duration
}

func parse(args []string, stderr io.Writer) (config, error) {
	var cfg config

	flags := flag.NewFlagSet("host-health", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.host, "host", "", "name of this host, which labels its logs")
	flags.DurationVar(&cfg.retry, "retry", defaultRetry, "wait between attempts to reach Temporal")

	flags.StringVar(&cfg.tlsDir, "tls-dir", "", "directory with ca.pem, client.pem and client-key.pem")
	flags.StringVar(&cfg.tlsName, "tls-server-name", "", "server name the Temporal certificate must match")

	err := flags.Parse(args)
	if err != nil || flags.NArg() != 0 || cfg.host == "" || (cfg.tlsDir == "") != (cfg.tlsName == "") {
		_, _ = fmt.Fprintln(
			stderr,
			"usage: host-health -host NAME [-address HOST:PORT] [-retry DURATION]"+
				" [-tls-dir DIR -tls-server-name NAME]",
		)

		return cfg, ErrUsage
	}

	return cfg, nil
}

// Run serves until ctx ends. It returns nil after a stop signal, ErrUsage for
// a bad flag, and any other error when the worker cannot serve.
func Run(ctx context.Context, args []string, stderr io.Writer) error {
	cfg, err := parse(args, stderr)
	if err != nil {
		return err
	}

	logger := slog.New(slog.NewJSONHandler(stderr, nil)).With("host", cfg.host)

	err = serve(ctx, logger, cfg)
	if err != nil {
		logger.ErrorContext(ctx, "serve failed", "error", err)
	}

	return err
}
