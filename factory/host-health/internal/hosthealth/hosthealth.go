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
)

const (
	// Namespace holds both task queues.
	Namespace = "host-health"
	// SharedQueue is polled by the workers of every host.
	SharedQueue = "host-health"
)

// HostQueue is the queue only the worker of host polls.
func HostQueue(host string) string { return SharedQueue + "-" + host }

// Exit codes of the host-health process.
const (
	exitOK      = 0 // The worker stopped after a stop signal.
	exitFailure = 1 // The worker could not serve and stopped.
	exitUsage   = 2 // A flag is missing or invalid.
)

const tlsUsage = "[-tls-ca FILE] [-tls-cert FILE -tls-key FILE]"

var errUsage = errors.New("usage")

type config struct {
	address string
	host    string
	tlsCA   string
	tlsCert string
	tlsKey  string
}

func parse(args []string, stderr io.Writer) (config, error) {
	var cfg config

	flags := flag.NewFlagSet("host-health", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.host, "host", "", "name of this host, which picks the host queue")
	flags.StringVar(&cfg.tlsCA, "tls-ca", "", "PEM file of the CA that signed the Temporal frontend")
	flags.StringVar(&cfg.tlsCert, "tls-cert", "", "PEM file of the client certificate, with -tls-key")
	flags.StringVar(&cfg.tlsKey, "tls-key", "", "PEM file of the client key, with -tls-cert")

	err := flags.Parse(args)
	if err != nil || flags.NArg() != 0 || cfg.host == "" || (cfg.tlsCert == "") != (cfg.tlsKey == "") {
		_, _ = fmt.Fprintln(stderr, "usage: host-health -host NAME [-address HOST:PORT]", tlsUsage)

		return cfg, errUsage
	}

	return cfg, nil
}

// Run serves until ctx ends and returns the process exit code.
func Run(ctx context.Context, args []string, stderr io.Writer) int {
	cfg, err := parse(args, stderr)
	if err != nil {
		return exitUsage
	}

	err = serve(ctx, cfg)
	if err != nil {
		logger := slog.New(slog.NewJSONHandler(stderr, nil))
		logger.ErrorContext(ctx, "serve failed", "error", err)

		return exitFailure
	}

	return exitOK
}
