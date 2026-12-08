// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"time"

	"go.temporal.io/sdk/worker"

	sdk "go.temporal.io/sdk/client"
)

// sharedOptions makes the worker of the shared queue run local activities
// only, so the shared queue never carries a task for another host.
func sharedOptions(onFatal func(error)) worker.Options {
	var options worker.Options

	options.WorkerStopTimeout = stopTimeout
	options.OnFatalError = onFatal
	options.LocalActivityWorkerOnly = true

	return options
}

var errNoCA = errors.New("no certificate in ca.pem")

// clientTLS verifies the server against dir/ca.pem and serverName. It reads
// the client key pair on every handshake, so a replaced leaf takes effect on
// the next connection.
func clientTLS(dir, serverName string) (*tls.Config, error) {
	root, err := os.OpenRoot(dir)
	if err != nil {
		return nil, fmt.Errorf("open TLS directory: %w", err)
	}
	defer root.Close()

	caPEM, err := root.ReadFile("ca.pem")
	if err != nil {
		return nil, fmt.Errorf("read CA: %w", err)
	}

	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(caPEM) {
		return nil, errNoCA
	}

	load := func() (*tls.Certificate, error) {
		pair, loadErr := tls.LoadX509KeyPair(filepath.Join(dir, "client.pem"), filepath.Join(dir, "client-key.pem"))
		if loadErr != nil {
			return nil, fmt.Errorf("load client certificate: %w", loadErr)
		}

		return &pair, nil
	}

	_, err = load()
	if err != nil {
		return nil, err
	}

	var config tls.Config

	config.MinVersion, config.RootCAs, config.ServerName = tls.VersionTLS12, pool, serverName
	config.GetClientCertificate = func(*tls.CertificateRequestInfo) (*tls.Certificate, error) { return load() }

	return &config, nil
}

// serve polls the shared queue until ctx ends. The SDK memoizes Start, so a failed
// attempt cannot start again: each attempt builds a fresh worker.
func serve(ctx context.Context, logger *slog.Logger, cfg config) error {
	var options sdk.Options

	options.HostPort, options.Namespace = cfg.address, Namespace

	if cfg.tlsDir != "" {
		tlsConfig, err := clientTLS(cfg.tlsDir, cfg.tlsName)
		if err != nil {
			return fmt.Errorf("configure TLS: %w", err)
		}

		options.ConnectionOptions.TLS = tlsConfig
	}

	// A lazy client dials on first use, so an unreachable server fails Start
	// and not the build of the workers.
	rpc, err := sdk.NewLazyClient(options)
	if err != nil {
		return fmt.Errorf("build Temporal client: %w", err)
	}
	defer rpc.Close()

	for ctx.Err() == nil {
		err = attempt(ctx, rpc)
		if ctx.Err() != nil {
			return nil
		}

		logger.WarnContext(ctx, "workers stopped; retrying", "error", err)

		select {
		case <-ctx.Done():
		case <-time.After(cfg.retry):
		}
	}

	return nil
}

// attempt builds the worker, starts it, and holds until ctx ends or the worker
// fails. It stops the worker before it returns.
func attempt(ctx context.Context, rpc sdk.Client) error {
	failed := make(chan error, 1)
	poller := worker.New(rpc, SharedQueue, sharedOptions(func(err error) {
		select {
		case failed <- err:
		default:
		}
	}))

	err := poller.Start()
	if err == nil {
		select {
		case <-ctx.Done():
		case err = <-failed:
		}
	}

	poller.Stop()

	if err != nil {
		return fmt.Errorf("run worker: %w", err)
	}

	return nil
}
