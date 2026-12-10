// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package hosthealth runs the worker that polls the shared and the per-host task queues.
package hosthealth

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/support/output"

	sdk "go.temporal.io/sdk/client"
)

const (
	namespace          = "host-health"
	taskQueue          = "host-health"
	hostQueue          = taskQueue + "-"
	scheduleCommand    = "schedule"
	applyCommand       = "apply"
	certificateCommand = "certificate"
	statusCommand      = "status"
	usage              = "usage: host-health -host NAME [-address HOST:PORT] [-health-address HOST:PORT] " +
		"[-tls-ca FILE] [-tls-cert FILE -tls-key FILE [-renew-url URL -renew-root FILE]]\n" +
		"       host-health schedule apply -hosts NAME,NAME... [-path DIR] [-address HOST:PORT] " +
		"[-tls-ca FILE] [-tls-cert FILE -tls-key FILE]"
)

// Exit codes of the host-health process.
const (
	exitOK      = 0 // The worker stopped after a stop signal.
	exitFailure = 1 // The worker could not serve and stopped.
	exitUsage   = 2 // A flag is missing or invalid.
)

var (
	errNoCertificate = errors.New("no certificate in file")
	errUsage         = errors.New(usage)
)

type config struct {
	address string
	health  string
	host    string
	hosts   string
	path    string
	tlsCA   string
	tlsCert string
	tlsKey  string

	renewURL  string
	renewRoot string
}

// Run serves until ctx ends, drains within 30 seconds, and returns the process exit code.
// The command "schedule apply" upserts the sweep Schedule instead and prints the hosts it removed to stdout.
// The certificate status leaf runs instead when args start with its name.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	streams := output.Streams{Stdout: stdout, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}
	// Keep the fixed text protocol that the deployment commands use.
	writer, err := output.Resolve(nil, output.Plain, nil, streams)
	if err != nil {
		return report(writer, err, exitFailure)
	}

	if isCommand(args, certificateCommand, statusCommand) {
		return runStatus(args[2:], writer)
	}

	var cfg config

	flags := flag.NewFlagSet("host-health", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.tlsCA, "tls-ca", "", "PEM file of the CA that signed the Temporal frontend")
	flags.StringVar(&cfg.tlsCert, "tls-cert", "", "PEM file of the client certificate, with -tls-key")
	flags.StringVar(&cfg.tlsKey, "tls-key", "", "PEM file of the client key, with -tls-cert")

	applying := isCommand(args, scheduleCommand, applyCommand)
	if applying {
		args = args[2:]

		flags.StringVar(&cfg.hosts, "hosts", "", "comma-separated host names of the sweep")
		flags.StringVar(&cfg.path, "path", "/", "path whose disk each host reads")
	} else {
		flags.StringVar(
			&cfg.health,
			"health-address",
			"127.0.0.1:8080",
			"loopback address that serves /healthz and /readyz",
		)
		flags.StringVar(&cfg.host, "host", "", "host name that selects the host-health-<host> task queue")
		flags.StringVar(&cfg.renewURL, "renew-url", "", "renew endpoint of the CA, with -renew-root and -tls-cert")
		flags.StringVar(&cfg.renewRoot, "renew-root", "", "PEM file of the only root of a renewed chain")
	}

	err = flags.Parse(args)
	if err != nil || flags.NArg() != 0 || (cfg.tlsCert == "") != (cfg.tlsKey == "") ||
		(cfg.hosts == "" && cfg.host == "") ||
		(cfg.renewURL == "") != (cfg.renewRoot == "") || (cfg.renewURL != "" && cfg.tlsCert == "") {
		return report(writer, errUsage, exitUsage)
	}

	logger := slog.New(slog.NewJSONHandler(stderr, nil))

	if applying {
		err = apply(ctx, cfg, writer)
	} else {
		err = serve(ctx, logger, cfg)
	}

	if err != nil {
		logger.ErrorContext(ctx, "host-health failed", "error", err)

		return exitFailure
	}

	return exitOK
}

func report(writer output.Writer, err error, code int) int {
	writeErr := writer.Diagnostic(err)
	if writeErr != nil {
		return exitFailure
	}

	return code
}

// isCommand reports whether args start with the two command words.
func isCommand(args []string, first, second string) bool {
	return len(args) >= 2 && args[0] == first && args[1] == second
}

func apply(ctx context.Context, cfg config, writer output.Writer) error {
	options, err := clientOptions(cfg)
	if err != nil {
		return err
	}

	rpc, err := sdk.NewLazyClient(options)
	if err != nil {
		return fmt.Errorf("build Temporal client: %w", err)
	}
	defer rpc.Close()

	removed, err := applySchedule(ctx, rpc, Input{Path: cfg.path, Hosts: strings.Split(cfg.hosts, ",")})
	if err != nil {
		return err
	}

	for _, host := range removed {
		err = writer.Result("removed "+host, nil)
		if err != nil {
			return fmt.Errorf("print the removed hosts: %w", err)
		}
	}

	return nil
}

// tlsConfig builds the client TLS configuration. The key pair loads on every
// handshake, so a renewed leaf takes effect without a restart.
func tlsConfig(cfg config) (*tls.Config, error) {
	conf := new(tls.Config)
	conf.MinVersion = tls.VersionTLS12

	if cfg.tlsCA != "" {
		pem, err := os.ReadFile(cfg.tlsCA)
		if err != nil {
			return nil, fmt.Errorf("read the Temporal CA: %w", err)
		}

		conf.RootCAs = x509.NewCertPool()
		if !conf.RootCAs.AppendCertsFromPEM(pem) {
			return nil, fmt.Errorf("%w: %s", errNoCertificate, cfg.tlsCA)
		}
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
