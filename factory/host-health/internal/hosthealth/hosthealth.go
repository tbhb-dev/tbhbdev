// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package hosthealth runs the worker that polls the host-health task queue.
package hosthealth

import (
	"context"
	"flag"
	"fmt"
	"io"
	"log/slog"
)

const (
	namespace = "host-health"
	taskQueue = "host-health"
	usage     = "usage: host-health [-address HOST:PORT] [-tls-ca FILE] [-tls-cert FILE -tls-key FILE]"
)

// Exit codes of the host-health process.
const (
	exitOK      = 0 // The worker stopped after a stop signal.
	exitFailure = 1 // The worker could not serve and stopped.
	exitUsage   = 2 // A flag is missing or invalid.
)

type config struct {
	address string
	tlsCA   string
	tlsCert string
	tlsKey  string
}

func parse(args []string, stderr io.Writer) (config, bool) {
	var cfg config

	flags := flag.NewFlagSet("host-health", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.tlsCA, "tls-ca", "", "PEM file of the CA that signed the Temporal frontend")
	flags.StringVar(&cfg.tlsCert, "tls-cert", "", "PEM file of the client certificate, with -tls-key")
	flags.StringVar(&cfg.tlsKey, "tls-key", "", "PEM file of the client key, with -tls-cert")

	err := flags.Parse(args)
	if err != nil || flags.NArg() != 0 || (cfg.tlsCert == "") != (cfg.tlsKey == "") {
		_, _ = fmt.Fprintln(stderr, usage)

		return cfg, false
	}

	return cfg, true
}

// Run serves until ctx ends and returns the process exit code.
func Run(ctx context.Context, args []string, stderr io.Writer) int {
	cfg, ok := parse(args, stderr)
	if !ok {
		return exitUsage
	}

	err := serve(ctx, cfg)
	if err != nil {
		slog.New(slog.NewJSONHandler(stderr, nil)).ErrorContext(ctx, "serve failed", "error", err)

		return exitFailure
	}

	return exitOK
}
