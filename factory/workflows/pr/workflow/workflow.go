// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package workflow reconciles GitHub pull requests in skeleton mode.
package workflow

import (
	"fmt"
	"strconv"
	"time"

	"go.temporal.io/sdk/temporal"
	"go.temporal.io/sdk/workflow"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/contracts"
	"go.tbhb.dev/tbhbdev/factory/workflows/internal/ids"
)

const (
	reconcileInterval = 15 * time.Minute
	skeleton          = "skeleton"
	readPRActivity    = "ReadPR"
)

// PR records a skeleton decision and waits for a read to confirm a terminal state.
func PR(ctx workflow.Context, intake contracts.PRIntake) (contracts.PREnd, error) {
	var end contracts.PREnd

	number, err := strconv.ParseInt(intake.Fields["number"], 10, 64)
	if err != nil {
		return end, fmt.Errorf("parse PR number: %w", err)
	}

	end.PR = contracts.PRID{Repository: intake.Repository, Number: number}
	logger := workflow.GetLogger(ctx)
	selector := workflow.NewSelector(ctx)

	for _, signal := range [...]string{
		contracts.PROpened, contracts.PRSynchronized, contracts.PRCICompleted, contracts.PRReviewSubmitted,
		contracts.PRClosed,
	} {
		selector.AddReceive(workflow.GetSignalChannel(ctx, signal), func(channel workflow.ReceiveChannel, _ bool) {
			channel.Receive(ctx, nil)
		})
	}

	var retryPolicy temporal.RetryPolicy

	retryPolicy.MaximumAttempts = 1

	var activityOptions workflow.ActivityOptions

	activityOptions.ScheduleToCloseTimeout = time.Minute
	activityOptions.RetryPolicy = &retryPolicy
	ctx = workflow.WithActivityOptions(ctx, activityOptions)

	// Signals leave the timer armed, and late reads do not shift the polling schedule.
	pollStart := workflow.Now(ctx)
	pollDue, decisionPending := true, true

	for ; ctx.Err() == nil; selector.Select(ctx) {
		if pollDue {
			pollDue = false

			elapsed := workflow.Now(ctx).Sub(pollStart)
			delay := reconcileInterval - elapsed%reconcileInterval
			selector.AddFuture(workflow.NewTimer(ctx, delay), func(workflow.Future) {
				pollDue = true
			})
		}

		var snapshot PRSnapshot

		err = workflow.ExecuteActivity(ctx, readPRActivity, end.PR).Get(ctx, &snapshot)
		if err != nil {
			logger.Warn("Read PR failed", "error", err)

			continue
		}

		if decisionPending {
			logger.Info("pr_decided", "mode", skeleton, "pr", end.PR, "headSha", snapshot.HeadSHA)

			decisionPending = false
		}

		switch {
		case snapshot.Merged:
			end.Outcome = contracts.PRMerged
		case snapshot.Closed:
			end.Outcome = contracts.PRAbandoned
		}

		if end.Outcome != "" {
			execution := workflow.GetInfo(ctx).WorkflowExecution
			end.ReceiptID = ids.PRReceipt(contracts.PRWorkflowID(execution.ID), execution.RunID)
			end.HeadSHA = snapshot.HeadSHA
			logger.Info("pr_ended", "mode", skeleton, "receipt", end)

			return end, nil
		}
	}

	return end, fmt.Errorf("reconcile PR: %w", ctx.Err())
}
