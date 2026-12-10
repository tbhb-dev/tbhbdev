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
	"strings"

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
	version            = "dev"
	usage              = "usage: host-health --host NAME [--address HOST:PORT] [--health-address HOST:PORT] " +
		"[--tls-ca FILE] [--tls-cert FILE --tls-key FILE [--renew-url URL --renew-root FILE]]\n" +
		"       host-health schedule apply --hosts NAME,NAME... [--path DIR] [--address HOST:PORT] " +
		"[--tls-ca FILE] [--tls-cert FILE --tls-key FILE]\n" +
		"       host-health certificate status --host NAME --state-dir DIR --root FILE"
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
// The command "certificate status" runs the certificate status leaf instead.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	streams := output.Streams{Stdout: stdout, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}
	// Keep the fixed text protocol that the deployment commands use.
	writer, err := output.Resolve(nil, output.Plain, nil, streams)
	if err != nil {
		return report(writer, err, exitFailure)
	}

	logger := slog.New(slog.NewJSONHandler(stderr, nil))

	root := newRoot(ctx, logger, writer)
	root.SetArgs(args)
	root.SetOut(stdout)
	root.SetErr(stderr)

	err = root.ExecuteContext(ctx)

	var failure statusError

	switch {
	case err == nil:
		return exitOK
	case errors.Is(err, errUsage):
		return report(writer, err, exitUsage)
	case errors.As(err, &failure):
		return report(writer, fmt.Errorf("host-health: %w", failure.err), exitFailure)
	default:
		logger.ErrorContext(ctx, "host-health failed", "error", err)

		return exitFailure
	}
}

// newRoot builds the command tree: the root serves, and the leaves apply the Schedule and report the certificate.
func newRoot(ctx context.Context, logger *slog.Logger, writer output.Writer) *cobra.Command {
	var cfg config

	root := command.NewRoot(command.Options{
		Load:    nil,
		Name:    "host-health",
		Short:   "Poll the host-health task queues",
		Version: version,
	})
	root.Args = noArgs
	// Flag parsing errors can quote argument values, so the usage line stands alone.
	root.SetFlagErrorFunc(func(*cobra.Command, error) error { return errUsage })
	root.RunE = func(*cobra.Command, []string) error {
		if cfg.host == "" || !cfg.validTLS() || (cfg.renewURL == "") != (cfg.renewRoot == "") ||
			(cfg.renewURL != "" && cfg.tlsCert == "") {
			return errUsage
		}

		return serve(ctx, logger, cfg)
	}

	connectionFlags(root, &cfg)

	flags := root.Flags()
	flags.StringVar(
		&cfg.health,
		"health-address",
		"127.0.0.1:8080",
		"loopback address that serves /healthz and /readyz",
	)
	flags.StringVar(&cfg.host, "host", "", "host name that selects the host-health-<host> task queue")
	flags.StringVar(&cfg.renewURL, "renew-url", "", "renew endpoint of the CA, with --renew-root and --tls-cert")
	flags.StringVar(&cfg.renewRoot, "renew-root", "", "PEM file of the only root of a renewed chain")

	root.AddCommand(
		group(scheduleCommand, "Manage the sweep Schedule", applyLeaf(ctx, writer)),
		group(certificateCommand, "Inspect the client certificate", statusLeaf(writer)),
	)

	return root
}

// group returns a command that only holds leaves.
func group(use, short string, leaves ...*cobra.Command) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use = use
	cmd.Short = short
	cmd.Args = noArgs
	cmd.AddCommand(leaves...)

	return cmd
}

// applyLeaf returns the leaf that upserts the sweep Schedule.
func applyLeaf(ctx context.Context, writer output.Writer) *cobra.Command {
	var cfg config

	leaf := new(cobra.Command)
	leaf.Use = applyCommand
	leaf.Short = "Upsert the sweep Schedule"
	leaf.Args = noArgs
	leaf.RunE = func(*cobra.Command, []string) error {
		if cfg.hosts == "" || !cfg.validTLS() {
			return errUsage
		}

		return apply(ctx, cfg, writer)
	}

	connectionFlags(leaf, &cfg)
	leaf.Flags().StringVar(&cfg.hosts, "hosts", "", "comma-separated host names of the sweep")
	leaf.Flags().StringVar(&cfg.path, "path", "/", "path whose disk each host reads")

	return leaf
}

// connectionFlags adds the flags that reach the Temporal frontend.
func connectionFlags(cmd *cobra.Command, cfg *config) {
	flags := cmd.Flags()
	flags.StringVar(&cfg.address, "address", "localhost:7233", "Temporal frontend address")
	flags.StringVar(&cfg.tlsCA, "tls-ca", "", "PEM file of the CA that signed the Temporal frontend")
	flags.StringVar(&cfg.tlsCert, "tls-cert", "", "PEM file of the client certificate, with --tls-key")
	flags.StringVar(&cfg.tlsKey, "tls-key", "", "PEM file of the client key, with --tls-cert")
}

// validTLS reports whether the client certificate and key come together.
func (cfg config) validTLS() bool {
	return (cfg.tlsCert == "") == (cfg.tlsKey == "")
}

// noArgs rejects positional arguments as a usage error.
func noArgs(_ *cobra.Command, args []string) error {
	if len(args) > 0 {
		return errUsage
	}

	return nil
}

func report(writer output.Writer, err error, code int) int {
	writeErr := writer.Diagnostic(err)
	if writeErr != nil {
		return exitFailure
	}

	return code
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
