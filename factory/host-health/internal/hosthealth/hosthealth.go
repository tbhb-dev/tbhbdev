// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package hosthealth runs the worker that polls the shared and the per-host task queues.
package hosthealth

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/command"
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
		"[--disk-mount DIR]... [--otel-endpoint URL] [--otel-interval DURATION] " +
		"[-tls-ca FILE] [-tls-cert FILE -tls-key FILE [-renew-url URL -renew-root FILE]]\n" +
		"       host-health schedule apply -hosts NAME,NAME... [-path DIR] [-address HOST:PORT] " +
		"[-tls-ca FILE] [-tls-cert FILE -tls-key FILE]"
)

var (
	errNoCertificate = errors.New("no certificate in file")
	errUsage         = &UsageError{message: usage}
)

// UsageError carries the usage diagnostic for missing or invalid arguments.
type UsageError struct {
	message string
}

func (e *UsageError) Error() string { return e.message }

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

	otelEndpoint string
	diskMounts   []string
	otelInterval time.Duration
}

// Run serves until ctx ends and drains within 30 seconds.
// The command "schedule apply" upserts the sweep Schedule instead and prints the hosts it removed to stdout.
// The certificate status leaf runs instead when args start with its name.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer) error {
	streams := output.Streams{Stdout: stdout, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}
	// Keep the fixed text protocol that the deployment commands use.
	writer, err := output.Resolve(nil, output.Plain, nil, streams)
	if err != nil {
		return report(writer, err)
	}

	root := command.NewRoot(
		command.Options{Load: nil, Name: "host-health", Short: "Run the host health worker", Version: ""},
	)
	// Deployment callers use a fixed set of flags and diagnostics.
	root.ResetFlags()

	schedule := &cobra.Command{Use: scheduleCommand}
	sweep := &cobra.Command{Use: applyCommand}
	certificate := &cobra.Command{Use: certificateCommand}
	status := &cobra.Command{Use: statusCommand}

	schedule.AddCommand(sweep)
	certificate.AddCommand(status)
	root.AddCommand(schedule, certificate)

	var cfg config

	cfg.bindTemporalFlags(root)
	cfg.bindTemporalFlags(sweep)

	workerFlags := root.Flags()
	workerFlags.StringVar(&cfg.health, "health-address", "127.0.0.1:8080", "loopback address for /healthz and /readyz")
	workerFlags.StringVar(&cfg.host, "host", "", "host name that selects the host-health-<host> task queue")
	workerFlags.StringVar(&cfg.renewURL, "renew-url", "", "renew endpoint of the CA, with -renew-root and -tls-cert")
	workerFlags.StringVar(&cfg.renewRoot, "renew-root", "", "PEM file of the only root of a renewed chain")
	workerFlags.StringArrayVar(&cfg.diskMounts, "disk-mount", nil, "additional disk mount to check, repeatable")
	workerFlags.StringVar(&cfg.otelEndpoint, "otel-endpoint", "", "OpenTelemetry collector base URL for OTLP/HTTP")
	workerFlags.DurationVar(&cfg.otelInterval, "otel-interval", metricInterval, "OpenTelemetry metric export interval")

	sweepFlags := sweep.Flags()
	sweepFlags.StringVar(&cfg.hosts, "hosts", "", "comma-separated host names of the sweep")
	sweepFlags.StringVar(&cfg.path, "path", "/", "path whose disk each host reads")

	logger := slog.New(slog.NewJSONHandler(stderr, nil))
	root.RunE = func(*cobra.Command, []string) error { return serve(ctx, logger, cfg) }
	sweep.RunE = func(*cobra.Command, []string) error { return apply(ctx, cfg, writer) }

	// Only leading words select a command. Flag values can also be command names.
	words := args
	if end := slices.IndexFunc(
		args,
		func(arg string) bool { return arg == "" || strings.HasPrefix(arg, "-") },
	); end >= 0 {
		words = args[:end]
	}

	cmd, remaining, err := root.Find(words)
	if err != nil {
		return report(writer, errUsage)
	}

	args = args[len(words)-len(remaining):]
	if cmd == status {
		return runStatus(cmd, args, writer)
	}

	if cmd.RunE == nil || !parseFlags(cmd, args) || (cfg.tlsCert == "") != (cfg.tlsKey == "") ||
		(cfg.hosts == "" && cfg.host == "") ||
		(cfg.renewURL == "") != (cfg.renewRoot == "") || (cfg.renewURL != "" && cfg.tlsCert == "") {
		return report(writer, errUsage)
	}

	err = cmd.RunE(cmd, nil)
	if err != nil {
		logger.ErrorContext(ctx, "host-health failed", "error", err)

		return fmt.Errorf("execute host-health command: %w", err)
	}

	return nil
}

func (cfg *config) bindTemporalFlags(cmd *cobra.Command) {
	flags := cmd.Flags()
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.tlsCA, "tls-ca", "", "PEM file of the CA that signed the Temporal frontend")
	flags.StringVar(&cfg.tlsCert, "tls-cert", "", "PEM file of the client certificate, with -tls-key")
	flags.StringVar(&cfg.tlsKey, "tls-key", "", "PEM file of the client key, with -tls-cert")
}

func report(writer output.Writer, err error) error {
	writeErr := writer.Diagnostic(err)
	if writeErr != nil {
		return fmt.Errorf("report the failure: %w", writeErr)
	}

	return err
}

// parseFlags accepts the single-dash long options used by deployment callers.
// Every option takes a value, which may itself start with a dash.
func parseFlags(cmd *cobra.Command, args []string) bool {
	args = slices.Clone(args)
	for index := 0; index < len(args); index++ {
		arg := args[index]
		if arg == "--" || arg == "-" || !strings.HasPrefix(arg, "-") {
			break
		}

		if !strings.HasPrefix(arg, "--") {
			args[index] = "-" + arg
		}

		if !strings.Contains(arg, "=") {
			index++
		}
	}

	flags := cmd.Flags()
	flags.SetInterspersed(false)

	// Flag parsing errors can quote argument values. Callers print fixed usage instead.
	flags.SetOutput(io.Discard)

	return flags.Parse(args) == nil && flags.NArg() == 0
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
