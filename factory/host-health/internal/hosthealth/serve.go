// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"sync"
	"sync/atomic"
	"time"

	"go.temporal.io/sdk/worker"

	sdk "go.temporal.io/sdk/client"
)

const (
	// stopTimeout bounds the drain of each worker. With healthStopTimeout it keeps
	// the whole drain under 30 seconds.
	stopTimeout       = 25 * time.Second
	healthStopTimeout = 2 * time.Second
	retryDelay        = 5 * time.Second
	healthTimeout     = 5 * time.Second
	maxBody           = 1 << 10
)

// serve polls the shared queue and the host queue until ctx ends. The SDK
// memoizes Start, so a failed attempt cannot start again: each attempt builds
// fresh workers. Readiness holds only while both workers poll.
func serve(ctx context.Context, logger *slog.Logger, cfg config) error {
	options, err := clientOptions(cfg)
	if err != nil {
		return err
	}

	rpc, err := sdk.NewLazyClient(options)
	if err != nil {
		return fmt.Errorf("build Temporal client: %w", err)
	}
	defer rpc.Close()

	if cfg.renewURL != "" {
		go renewLoop(ctx, logger, cfg)
	}

	var listen net.ListenConfig

	listener, err := listen.Listen(ctx, "tcp", cfg.health)
	if err != nil {
		return fmt.Errorf("listen for health checks: %w", err)
	}

	var ready atomic.Bool

	server := healthServer(&ready)

	go func() {
		serveErr := server.Serve(listener)
		if !errors.Is(serveErr, http.ErrServerClosed) {
			logger.ErrorContext(ctx, "health server stopped", "error", serveErr)
		}
	}()

	for ctx.Err() == nil {
		err = attempt(ctx, rpc, cfg.host, &ready)
		if ctx.Err() != nil {
			break
		}

		logger.WarnContext(ctx, "workers stopped; retrying", "error", err)

		select {
		case <-ctx.Done():
		case <-time.After(retryDelay):
		}
	}

	stopCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), healthStopTimeout)
	defer cancel()

	err = server.Shutdown(stopCtx)
	if err != nil {
		logger.WarnContext(ctx, "health server did not drain", "error", err)
	}

	return nil
}

// clientOptions builds the Temporal client options of cfg. The client they build is lazy: it dials on first use,
// so an unreachable server fails Start or the first call and not the build.
func clientOptions(cfg config) (sdk.Options, error) {
	var options sdk.Options

	options.HostPort, options.Namespace = cfg.address, namespace

	if cfg.tlsCA != "" || cfg.tlsCert != "" {
		conf, err := tlsConfig(cfg)
		if err != nil {
			return options, fmt.Errorf("configure TLS: %w", err)
		}

		options.ConnectionOptions.TLS = conf
	}

	return options, nil
}

// healthServer answers /healthz while the process runs and /readyz while ready is set.
func healthServer(ready *atomic.Bool) *http.Server {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(resp http.ResponseWriter, _ *http.Request) {
		resp.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /readyz", func(resp http.ResponseWriter, _ *http.Request) {
		if ready.Load() {
			resp.WriteHeader(http.StatusOK)

			return
		}

		resp.WriteHeader(http.StatusServiceUnavailable)
	})

	var server http.Server

	server.Handler = http.MaxBytesHandler(mux, maxBody)
	server.ReadHeaderTimeout, server.ReadTimeout = healthTimeout, healthTimeout
	server.WriteTimeout, server.IdleTimeout = healthTimeout, healthTimeout

	return &server
}

// attempt builds the workers, starts them, and holds until ctx ends or a
// worker fails. It clears readiness first and stops both workers before it returns.
func attempt(ctx context.Context, rpc sdk.Client, host string, ready *atomic.Bool) error {
	failed := make(chan error, 1)
	onFatal := func(err error) {
		select {
		case failed <- err:
		default:
		}
	}

	var sharedOptions, hostOptions worker.Options

	sharedOptions.LocalActivityWorkerOnly = true
	sharedOptions.WorkerStopTimeout, sharedOptions.OnFatalError = stopTimeout, onFatal
	hostOptions.DisableWorkflowWorker = true
	hostOptions.WorkerStopTimeout, hostOptions.OnFatalError = stopTimeout, onFatal

	shared := worker.New(rpc, taskQueue, sharedOptions)
	shared.RegisterWorkflowWithOptions(Sweep, sweepOptions())

	workers := []worker.Worker{shared, worker.New(rpc, hostQueue+host, hostOptions)}

	var err error

	for _, polling := range workers {
		err = polling.Start()
		if err != nil {
			break
		}
	}

	if err == nil {
		ready.Store(true)

		select {
		case <-ctx.Done():
		case err = <-failed:
		}

		ready.Store(false)
	}

	var group sync.WaitGroup
	for _, polling := range workers {
		group.Go(polling.Stop)
	}

	group.Wait()

	if err != nil {
		return fmt.Errorf("run workers: %w", err)
	}

	return nil
}
