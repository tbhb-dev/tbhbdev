// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package hosthealth runs the worker that polls the shared and the per-host task queues.
package hosthealth

import (
	"context"
	"crypto/tls"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"

	"go.temporal.io/sdk/worker"

	sdk "go.temporal.io/sdk/client"
)

const (
	namespace = "host-health"
	taskQueue = "host-health"
	hostQueue = taskQueue + "-"
	usage     = "usage: host-health -host NAME [-address HOST:PORT] [-tls-ca FILE] [-tls-cert FILE -tls-key FILE]"
)

// Exit codes of the host-health process.
const (
	exitOK      = 0 // The worker stopped after a stop signal.
	exitFailure = 1 // The worker could not serve and stopped.
	exitUsage   = 2 // A flag is missing or invalid.
)

var errNoCertificate = errors.New("no certificate in file")

type config struct {
	address string
	host    string
	tlsCA   string
	tlsCert string
	tlsKey  string
}

// Run dispatches subcommands or serves until ctx ends and returns the process exit code.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	if len(args) > 0 {
		switch args[0] {
		case "enroll":
			return runEnroll(ctx, args[1:], stderr)
		case "certificate":
			if len(args) > 1 && args[1] == "status" {
				return runCertStatus(ctx, args[2:], stdout, stderr)
			}

			_, _ = fmt.Fprintln(stderr, certStatusUsage)

			return exitUsage
		}
	}

	return runServe(ctx, args, stderr)
}

func runServe(ctx context.Context, args []string, stderr io.Writer) int {
	var cfg config

	flags := flag.NewFlagSet("host-health", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.host, "host", "", "host name that selects the host-health-<host> task queue")
	flags.StringVar(&cfg.tlsCA, "tls-ca", "", "PEM file of the CA that signed the Temporal frontend")
	flags.StringVar(&cfg.tlsCert, "tls-cert", "", "PEM file of the client certificate, with -tls-key")
	flags.StringVar(&cfg.tlsKey, "tls-key", "", "PEM file of the client key, with -tls-cert")

	err := flags.Parse(args)
	if err != nil || flags.NArg() != 0 || cfg.host == "" || (cfg.tlsCert == "") != (cfg.tlsKey == "") {
		_, _ = fmt.Fprintln(stderr, usage)

		return exitUsage
	}

	err = serve(ctx, cfg)
	if err != nil {
		slog.New(slog.NewJSONHandler(stderr, nil)).ErrorContext(ctx, "serve failed", "error", err)

		return exitFailure
	}

	return exitOK
}

// tlsConfig builds the client TLS configuration. The key pair loads on every
// handshake, so a renewed leaf takes effect without a restart.
func tlsConfig(cfg config) (*tls.Config, error) {
	conf := new(tls.Config)
	conf.MinVersion = tls.VersionTLS12

	if cfg.tlsCA != "" {
		pool, err := loadRootPool(cfg.tlsCA)
		if err != nil {
			return nil, err
		}

		conf.RootCAs = pool
	}

	if cfg.tlsCert != "" {
		load := func(*tls.CertificateRequestInfo) (*tls.Certificate, error) {
			pair, err := tls.LoadX509KeyPair(cfg.tlsCert, cfg.tlsKey)
			if err != nil {
				return nil, fmt.Errorf("load the client key pair: %w", err)
			}

			return &pair, nil
		}

		// Load once so a bad pair fails at startup instead of at the first dial.
		_, err := load(nil)
		if err != nil {
			return nil, err
		}

		conf.GetClientCertificate = load
	}

	return conf, nil
}

// serve polls the shared queue and the host queue until ctx ends.
func serve(ctx context.Context, cfg config) error {
	var options sdk.Options

	options.HostPort, options.Namespace = cfg.address, namespace

	if cfg.tlsCA != "" || cfg.tlsCert != "" {
		conf, err := tlsConfig(cfg)
		if err != nil {
			return fmt.Errorf("configure TLS: %w", err)
		}

		options.ConnectionOptions.TLS = conf
	}

	rpc, err := sdk.DialContext(ctx, options)
	if err != nil {
		return fmt.Errorf("connect to Temporal: %w", err)
	}
	defer rpc.Close()

	var workerOptions worker.Options

	workerOptions.LocalActivityWorkerOnly = true
	shared := worker.New(rpc, taskQueue, workerOptions)

	err = shared.Start()
	if err != nil {
		return fmt.Errorf("start the shared queue worker: %w", err)
	}
	defer shared.Stop()

	var hostOptions worker.Options

	hostOptions.DisableWorkflowWorker = true
	perHost := worker.New(rpc, hostQueue+cfg.host, hostOptions)

	err = perHost.Start()
	if err != nil {
		return fmt.Errorf("start the host queue worker: %w", err)
	}
	defer perHost.Stop()

	<-ctx.Done()

	return nil
}
