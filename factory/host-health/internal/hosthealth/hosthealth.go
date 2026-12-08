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

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/exit"
)

const (
	// Namespace holds both task queues.
	Namespace = "host-health"
	// SharedQueue is polled by the workers of every host.
	SharedQueue = "host-health"
	// stopTimeout bounds how long a worker drains its tasks, which keeps a
	// stop signal's drain inside 30 seconds.
	stopTimeout  = 25 * time.Second
	defaultRetry = 5 * time.Second
	// defaultHealth is a loopback address, so only the host itself reads the
	// health endpoints.
	defaultHealth = "127.0.0.1:8081"
	healthTimeout = 5 * time.Second
)

// HostQueue is the queue only the worker of host polls.
func HostQueue(host string) string { return SharedQueue + "-" + host }

var errUsage = errors.New("usage")

const usage = "usage: host-health -host NAME [-address HOST:PORT] [-health-address HOST:PORT] [-retry DURATION]" +
	" [-tls-ca FILE] [-tls-cert FILE -tls-key FILE]"

// tlsFiles holds the optional file paths of the Temporal TLS settings.
type tlsFiles struct {
	ca   string
	cert string
	key  string
}

type config struct {
	address    string
	healthAddr string
	host       string
	tls        tlsFiles
	retry      time.Duration
}

func parse(args []string, stderr io.Writer) (config, error) {
	var cfg config

	flags := flag.NewFlagSet("host-health", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.healthAddr, "health-address", defaultHealth, "address of the /healthz and /readyz endpoints")
	flags.DurationVar(&cfg.retry, "retry", defaultRetry, "wait between attempts to reach Temporal")
	flags.StringVar(&cfg.host, "host", "", "name of this host, which picks the host queue")
	flags.StringVar(&cfg.tls.ca, "tls-ca", "", "file of the CA certificates that sign the Temporal frontend")
	flags.StringVar(&cfg.tls.cert, "tls-cert", "", "file of the client certificate; needs -tls-key")
	flags.StringVar(&cfg.tls.key, "tls-key", "", "file of the client private key; needs -tls-cert")

	err := flags.Parse(args)
	if err != nil || flags.NArg() != 0 || cfg.host == "" || (cfg.tls.cert == "") != (cfg.tls.key == "") {
		_, _ = fmt.Fprintln(stderr, usage)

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

	logger := slog.New(slog.NewJSONHandler(stderr, nil)).With("host", cfg.host)

	err = serve(ctx, logger, cfg)
	if err != nil {
		logger.ErrorContext(ctx, "serve failed", "error", err)

		return exit.Failure
	}

	return exit.OK
}
