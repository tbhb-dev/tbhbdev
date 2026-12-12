// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package activities connects build workflow tasks to the local runner.
package activities

import (
	"context"
	"fmt"
	"time"

	"go.temporal.io/sdk/activity"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/runs/client"
)

const (
	// RunIssue is the registered activity name.
	RunIssue = "run-issue"

	heartbeatInterval = 5 * time.Second
)

// Build runs issue builds on the worker's run host.
type Build struct {
	Local client.Client
}

// Run launches a build once under a name derived from its Temporal run ID.
func (build Build) Run(ctx context.Context, issue int) (client.Publication, error) {
	name := "poc-build-" + activity.GetInfo(ctx).WorkflowExecution.RunID
	brief := fmt.Sprintf(
		"Implement GitHub issue https://github.com/%s/issues/%d. Open a pull request that closes the issue.",
		client.Repository, issue,
	)

	ctx, cancel := context.WithCancel(ctx)
	defer cancel()

	stopping := activity.GetWorkerStopChannel(ctx)

	go func() {
		ticker := time.NewTicker(heartbeatInterval)
		defer ticker.Stop()

		for {
			select {
			case <-stopping:
				cancel()

				return
			case <-ctx.Done():
				return
			case <-ticker.C:
				activity.RecordHeartbeat(ctx)
			}
		}
	}()

	result, err := build.Local.Run(ctx, name, brief)
	if err != nil {
		return client.Publication{}, fmt.Errorf("run issue %d: %w", issue, err)
	}

	return result, nil
}
