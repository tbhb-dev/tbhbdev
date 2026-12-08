// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"fmt"

	"go.temporal.io/sdk/worker"

	sdk "go.temporal.io/sdk/client"
)

// sharedOptions makes the worker of the shared queue run local activities
// only, so the shared queue never carries a task for another host.
func sharedOptions() worker.Options {
	var options worker.Options

	options.LocalActivityWorkerOnly = true

	return options
}

// hostOptions makes the worker of the host queue poll activities only.
func hostOptions() worker.Options {
	var options worker.Options

	options.DisableWorkflowWorker = true

	return options
}

// serve polls both queues until ctx ends.
func serve(ctx context.Context, cfg config) error {
	var options sdk.Options

	options.HostPort, options.Namespace = cfg.address, Namespace

	rpc, err := sdk.DialContext(ctx, options)
	if err != nil {
		return fmt.Errorf("connect to Temporal: %w", err)
	}
	defer rpc.Close()

	shared := worker.New(rpc, SharedQueue, sharedOptions())
	host := worker.New(rpc, HostQueue(cfg.host), hostOptions())

	err = shared.Start()
	if err != nil {
		return fmt.Errorf("start the shared queue worker: %w", err)
	}
	defer shared.Stop()

	err = host.Start()
	if err != nil {
		return fmt.Errorf("start the host queue worker: %w", err)
	}
	defer host.Stop()

	<-ctx.Done()

	return nil
}
