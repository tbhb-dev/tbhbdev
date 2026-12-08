// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"fmt"
	"log/slog"
	"sync"
	"time"

	"go.temporal.io/sdk/worker"

	sdk "go.temporal.io/sdk/client"
)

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

// serve polls both queues until ctx ends. The SDK memoizes Start, so a failed
// attempt cannot start again: each attempt builds fresh workers.
func serve(ctx context.Context, logger *slog.Logger, cfg config) error {
	var options sdk.Options

	options.HostPort, options.Namespace = cfg.address, Namespace

	// A lazy client dials on first use, so an unreachable server fails Start
	// and not the build of the workers.
	rpc, err := sdk.NewLazyClient(options)
	if err != nil {
		return fmt.Errorf("build Temporal client: %w", err)
	}
	defer rpc.Close()

	for ctx.Err() == nil {
		err = attempt(ctx, rpc, cfg.host)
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

// attempt builds both workers, starts them, and holds until ctx ends or a
// worker fails. It stops both workers before it returns.
func attempt(ctx context.Context, rpc sdk.Client, host string) error {
	failed := make(chan error, 1)
	onFatal := func(err error) {
		select {
		case failed <- err:
		default:
		}
	}
	workers := []worker.Worker{
		worker.New(rpc, SharedQueue, sharedOptions(onFatal)),
		worker.New(rpc, HostQueue(host), hostOptions(onFatal)),
	}

	var startErr error

	for _, w := range workers {
		startErr = w.Start()
		if startErr != nil {
			break
		}
	}

	if startErr == nil {
		select {
		case <-ctx.Done():
		case startErr = <-failed:
		}
	}

	// Stop drains for up to stopTimeout, so stop the workers together.
	var group sync.WaitGroup

	for _, w := range workers {
		group.Go(w.Stop)
	}

	group.Wait()

	if startErr != nil {
		return fmt.Errorf("run workers: %w", startErr)
	}

	return nil
}
