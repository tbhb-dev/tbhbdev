// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command workflow-worker runs Temporal workflows for the event gateway.
package main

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
	"os/signal"
	"path/filepath"
	"syscall"
	"time"

	"go.temporal.io/sdk/worker"
	"go.temporal.io/sdk/workflow"

	sdk "go.temporal.io/sdk/client"
)

const (
	echoTimeout    = 10 * time.Second
	dialInfoWindow = 5 * time.Second
)

var errUsage = errors.New("usage: workflow-worker [-address HOST:PORT] [-namespace NAME] [-task-queue NAME] " +
	"[-tls-ca FILE] [-tls-cert FILE -tls-key FILE] [-tls-server-name NAME]")

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	logger := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	err := run(ctx, logger, os.Args[1:])

	stop()

	if err != nil {
		logger.ErrorContext(ctx, "workflow worker stopped", "error", err)
		os.Exit(1)
	}
}

// connectionTLS builds the dial TLS settings, or nil for a plaintext dial when no flag is set.
func connectionTLS(caFile, certFile, keyFile, serverName string) (*tls.Config, error) {
	if caFile == "" && certFile == "" && keyFile == "" && serverName == "" {
		return nil, nil //nolint:nilnil // The SDK uses a nil configuration for plaintext.
	}

	if (certFile == "") != (keyFile == "") {
		return nil, errUsage
	}

	config := new(tls.Config)
	config.MinVersion = tls.VersionTLS12
	config.ServerName = serverName

	if caFile != "" {
		pem, err := os.ReadFile(filepath.Clean(caFile))
		if err != nil {
			return nil, fmt.Errorf("read Temporal CA: %w", err)
		}

		config.RootCAs = x509.NewCertPool()
		if !config.RootCAs.AppendCertsFromPEM(pem) {
			return nil, fmt.Errorf("%w: no certificate in %s", errUsage, caFile)
		}
	}

	if certFile != "" {
		pair, err := tls.LoadX509KeyPair(certFile, keyFile)
		if err != nil {
			return nil, fmt.Errorf("load Temporal client key pair: %w", err)
		}

		config.Certificates = []tls.Certificate{pair}
	}

	return config, nil
}

// run serves the task queue until the context ends, then stops the worker.
func run(ctx context.Context, logger *slog.Logger, args []string) error {
	flags := flag.NewFlagSet("workflow-worker", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)

	address := flags.String("address", "localhost:7233", "Temporal frontend address")
	namespace := flags.String("namespace", "workflows", "Temporal namespace")
	taskQueue := flags.String("task-queue", "coordination", "task queue to poll")

	tlsCA := flags.String("tls-ca", "", "CA certificate file that signs the Temporal server certificate")
	tlsCert := flags.String("tls-cert", "", "client certificate file for mutual TLS")
	tlsKey := flags.String("tls-key", "", "client private key file for mutual TLS")
	tlsServerName := flags.String("tls-server-name", "", "server name to verify in the Temporal certificate")

	if flags.Parse(args) != nil || flags.NArg() != 0 {
		return errUsage
	}

	security, err := connectionTLS(*tlsCA, *tlsCert, *tlsKey, *tlsServerName)
	if err != nil {
		return err
	}

	var options sdk.Options

	options.HostPort, options.Namespace = *address, *namespace
	options.ConnectionOptions.TLS = security
	options.ConnectionOptions.GetSystemInfoTimeout = dialInfoWindow

	rpc, err := sdk.DialContext(ctx, options)
	if err != nil {
		return fmt.Errorf("dial Temporal at %s: %w", *address, err)
	}
	defer rpc.Close()

	var workerOptions worker.Options

	poller := worker.New(rpc, *taskQueue, workerOptions)
	// The SDK registers each function under its own name: ping and echo.
	poller.RegisterWorkflow(ping)
	poller.RegisterActivity(echo)

	err = poller.Start()
	if err != nil {
		return fmt.Errorf("start worker on %s: %w", *taskQueue, err)
	}

	logger.InfoContext(ctx, "workflow worker started", "address", *address,
		"namespace", *namespace, "task_queue", *taskQueue)

	<-ctx.Done()
	poller.Stop()
	logger.InfoContext(context.WithoutCancel(ctx), "workflow worker stopped")

	return nil
}

// ping returns its input through the echo activity.
func ping(ctx workflow.Context, input string) (string, error) {
	var options workflow.ActivityOptions

	options.StartToCloseTimeout = echoTimeout
	ctx = workflow.WithActivityOptions(ctx, options)

	var out string

	err := workflow.ExecuteActivity(ctx, echo, input).Get(ctx, &out)
	if err != nil {
		return "", fmt.Errorf("echo activity: %w", err)
	}

	return out, nil
}

func echo(_ context.Context, input string) (string, error) {
	return input, nil
}
