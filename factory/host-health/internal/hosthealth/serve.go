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

	"go.temporal.io/sdk/activity"
	"go.temporal.io/sdk/worker"

	sdk "go.temporal.io/sdk/client"
)

const (
	// The workers drain together, followed by the health server and exporter.
	// Their timeouts keep the whole drain under 30 seconds.
	stopTimeout     = 25 * time.Second
	shutdownTimeout = 2 * time.Second
	retryDelay      = 5 * time.Second
	healthTimeout   = 5 * time.Second
	maxBody         = 1 << 10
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

	provider, err := meterProvider(ctx, cfg)
	if err != nil {
		return err
	}
	defer drain(ctx, logger, "metrics", provider.Shutdown)

	checker, err := NewChecker(cfg.host, new(systemNetwork), systemDisk(cfg.diskMounts), systemMemory{},
		provider.Meter(taskQueue))
	if err != nil {
		return err
	}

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
	defer drain(ctx, logger, "health server", server.Shutdown)

	go func() {
		serveErr := server.Serve(listener)
		if !errors.Is(serveErr, http.ErrServerClosed) {
			logger.ErrorContext(ctx, "health server stopped", "error", serveErr)
		}
	}()

	for ctx.Err() == nil {
		err = attempt(ctx, rpc, checker, &ready)
		if ctx.Err() != nil {
			break
		}

		logger.WarnContext(ctx, "workers stopped; retrying", "error", err)

		select {
		case <-ctx.Done():
		case <-time.After(retryDelay):
		}
	}

	return nil
}

func drain(ctx context.Context, logger *slog.Logger, component string, shutdown func(context.Context) error) {
	stopCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), shutdownTimeout)
	defer cancel()

	err := shutdown(stopCtx)
	if err != nil {
		logger.WarnContext(stopCtx, "shutdown did not drain", "component", component, "error", err)
	}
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
func attempt(ctx context.Context, rpc sdk.Client, checker *Checker, ready *atomic.Bool) error {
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

	host := worker.New(rpc, hostQueue+checker.host, hostOptions)

	var checkOptions activity.RegisterOptions

	checkOptions.Name = checkActivity
	host.RegisterActivityWithOptions(checker.CheckHost, checkOptions)

	workers := []worker.Worker{shared, host}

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
