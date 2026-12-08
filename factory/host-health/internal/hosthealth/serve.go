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
	"net"
	"net/http"
	"os"
	"sync"
	"sync/atomic"
	"time"

	"go.temporal.io/sdk/worker"

	sdk "go.temporal.io/sdk/client"
)

// baseOptions bounds the drain of a worker and reports its fatal error.
func baseOptions(onFatal func(error)) worker.Options {
	var options worker.Options

	options.WorkerStopTimeout = stopTimeout
	options.OnFatalError = onFatal

	return options
}

// sharedOptions makes the worker of the shared queue run local activities
// only, so the shared queue never carries a task for another host.
func sharedOptions(onFatal func(error)) worker.Options {
	options := baseOptions(onFatal)
	options.LocalActivityWorkerOnly = true

	return options
}

// hostOptions makes the worker of the host queue poll activities only.
func hostOptions(onFatal func(error)) worker.Options {
	options := baseOptions(onFatal)
	options.DisableWorkflowWorker = true

	return options
}

// tlsConfig builds the client TLS configuration of the Temporal connection.
// It returns nil for plaintext when no file is set. The key pair loads on every
// connection, so a renewed leaf takes effect without a restart.
func tlsConfig(files tlsFiles) (*tls.Config, error) {
	var plaintext tlsFiles

	if files == plaintext {
		// The SDK uses a nil configuration for plaintext.
		var none *tls.Config

		return none, nil
	}

	config := new(tls.Config)
	config.MinVersion = tls.VersionTLS12

	if files.ca != "" {
		pem, err := os.ReadFile(files.ca)
		if err != nil {
			return nil, fmt.Errorf("read the Temporal CA: %w", err)
		}

		config.RootCAs = x509.NewCertPool()
		if !config.RootCAs.AppendCertsFromPEM(pem) {
			return nil, fmt.Errorf("%w in %s", errNoCertificate, files.ca)
		}
	}

	if files.cert != "" {
		// Load once so a bad pair fails at startup instead of at the first dial.
		_, err := loadKeyPair(files)
		if err != nil {
			return nil, err
		}

		config.GetClientCertificate = func(*tls.CertificateRequestInfo) (*tls.Certificate, error) {
			return loadKeyPair(files)
		}
	}

	return config, nil
}

var (
	errNoCertificate  = errors.New("no certificate")
	errInvalidKeyPair = errors.New("invalid key pair")

	_ error = (*os.PathError)(nil)
)

// loadKeyPair reads the client leaf. Its errors name the files, never contents.
func loadKeyPair(files tlsFiles) (*tls.Certificate, error) {
	pair, err := tls.LoadX509KeyPair(files.cert, files.key)
	if err != nil {
		if pathError, ok := errors.AsType[*os.PathError](err); ok {
			return nil, fmt.Errorf("read the client key pair: %w", pathError)
		}

		return nil, fmt.Errorf("%w for the client key pair in %s and %s", errInvalidKeyPair, files.cert, files.key)
	}

	return &pair, nil
}

// healthHandler answers /healthz while the process runs and /readyz while the
// workers poll. A worker that drains or waits to retry is not ready.
func healthHandler(ready *atomic.Bool) http.Handler {
	mux := http.NewServeMux()

	mux.HandleFunc("GET /healthz", func(http.ResponseWriter, *http.Request) {})
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, _ *http.Request) {
		if !ready.Load() {
			w.WriteHeader(http.StatusServiceUnavailable)
		}
	})

	return mux
}

// serve polls both queues until ctx ends. The SDK memoizes Start, so a failed
// attempt cannot start again: each attempt builds fresh workers.
func serve(ctx context.Context, logger *slog.Logger, cfg config) error {
	var options sdk.Options

	options.HostPort, options.Namespace = cfg.address, Namespace

	tlsOptions, err := tlsConfig(cfg.tls)
	if err != nil {
		return fmt.Errorf("configure TLS: %w", err)
	}

	options.ConnectionOptions.TLS = tlsOptions

	// A lazy client dials on first use, so an unreachable server fails Start
	// and not the build of the workers.
	rpc, err := sdk.NewLazyClient(options)
	if err != nil {
		return fmt.Errorf("build Temporal client: %w", err)
	}
	defer rpc.Close()

	var listen net.ListenConfig

	listener, err := listen.Listen(ctx, "tcp", cfg.healthAddr)
	if err != nil {
		return fmt.Errorf("listen for health checks: %w", err)
	}

	var (
		ready  atomic.Bool
		health http.Server
	)

	health.Handler, health.ReadHeaderTimeout = healthHandler(&ready), healthTimeout

	go func() {
		serveErr := health.Serve(listener)
		if !errors.Is(serveErr, http.ErrServerClosed) {
			logger.ErrorContext(ctx, "health endpoints stopped", "error", serveErr)
		}
	}()

	defer func() { _ = health.Close() }()

	for ctx.Err() == nil {
		err = attempt(ctx, rpc, cfg.host, &ready)
		if ctx.Err() != nil {
			break
		}

		logger.WarnContext(ctx, "workers stopped; retrying", "error", err)

		select {
		case <-ctx.Done():
		case <-time.After(cfg.retry):
		}
	}

	return nil
}

// attempt builds both workers, starts them, and holds until ctx ends or a
// worker fails. It stops both workers before it returns.
func attempt(ctx context.Context, rpc sdk.Client, host string, ready *atomic.Bool) error {
	failed := make(chan error, 1)
	onFatal := func(err error) {
		select {
		case failed <- err:
		default:
		}
	}

	shared := worker.New(rpc, SharedQueue, sharedOptions(onFatal))
	hosted := worker.New(rpc, HostQueue(host), hostOptions(onFatal))

	err := shared.Start()
	if err == nil {
		err = hosted.Start()
	}

	if err == nil {
		ready.Store(true)

		select {
		case <-ctx.Done():
		case err = <-failed:
		}

		ready.Store(false)
	}

	// Both drains share the stop timeout, so they run together.
	var group sync.WaitGroup

	group.Go(shared.Stop)
	group.Go(hosted.Stop)
	group.Wait()

	if err != nil {
		return fmt.Errorf("run workers: %w", err)
	}

	return nil
}
