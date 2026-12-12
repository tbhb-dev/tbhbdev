// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package build runs the PoC build poller on a local run host.
package build

import (
	"context"
	"errors"
	"fmt"
	"strconv"
	"time"

	"go.temporal.io/sdk/activity"
	"go.temporal.io/sdk/temporal"
	"go.temporal.io/sdk/worker"
	"go.temporal.io/sdk/workflow"

	sdk "go.temporal.io/sdk/client"

	"go.tbhb.dev/tbhbdev/factory/workflows/build/activities"
	"go.tbhb.dev/tbhbdev/factory/workflows/internal/runs/client"
)

const (
	buildTimeout     = time.Hour
	heartbeatTimeout = 30 * time.Second
)

var errIssue = errors.New("expected a PoC issue number")

type issueEvent struct {
	Fields     map[string]string `json:"fields"`
	Repository string            `json:"repository"`
}

// Build publishes the pull request for a PoC issue.
func Build(ctx workflow.Context, event issueEvent) (client.Publication, error) {
	number, err := strconv.Atoi(event.Fields["number"])
	if err != nil || number < 1 || event.Repository != client.Repository {
		return client.Publication{}, errIssue
	}

	var options workflow.ActivityOptions

	options.StartToCloseTimeout = buildTimeout
	options.HeartbeatTimeout = heartbeatTimeout
	options.WaitForCancellation = true
	options.RetryPolicy = new(temporal.RetryPolicy)
	// The run host owns the launch once the activity starts.
	options.RetryPolicy.MaximumAttempts = 1

	ctx = workflow.WithActivityOptions(ctx, options)

	var result client.Publication

	err = workflow.ExecuteActivity(ctx, activities.RunIssue, number).Get(ctx, &result)
	if err != nil {
		return client.Publication{}, fmt.Errorf("build issue %d: %w", number, err)
	}

	return result, nil
}

// Run registers the local runner and polls the PoC build queue until ctx ends.
func Run(ctx context.Context, address, namespace, requestPath string) error {
	local, err := client.Open(requestPath)
	if err != nil {
		return fmt.Errorf("configure build runner: %w", err)
	}

	var dial sdk.Options

	dial.HostPort, dial.Namespace = address, namespace

	rpc, err := sdk.DialContext(ctx, dial)
	if err != nil {
		return fmt.Errorf("dial Temporal: %w", err)
	}
	defer rpc.Close()

	var workerOptions worker.Options

	workerOptions.WorkerStopTimeout = heartbeatTimeout

	poller := worker.New(rpc, "poc-build", workerOptions)
	poller.RegisterWorkflow(Build)

	var registration activity.RegisterOptions

	registration.Name = activities.RunIssue
	poller.RegisterActivityWithOptions(activities.Build{Local: local}.Run, registration)

	err = poller.Start()
	if err != nil {
		return fmt.Errorf("start build worker: %w", err)
	}
	defer poller.Stop()

	<-ctx.Done()

	return nil
}
