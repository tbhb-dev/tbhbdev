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

	var retryPolicy temporal.RetryPolicy

	retryPolicy.MaximumAttempts = 1
	ctx = workflow.WithRetryPolicy(workflow.WithScheduleToCloseTimeout(ctx, time.Minute), retryPolicy)

	pollStart := workflow.Now(ctx)
	discardSignal := func(channel workflow.ReceiveChannel, _ bool) { channel.Receive(ctx, nil) }

	var poll workflow.Future

	for decisionPending := true; ; {
		// A due poll takes priority over signals buffered during the previous read.
		switch {
		case poll == nil, poll.IsReady():
			poll = nil
		default:
			selector := workflow.NewSelector(ctx).AddFuture(poll, func(workflow.Future) {
				poll = nil
			})

			selector.AddReceive(workflow.GetSignalChannel(ctx, contracts.PROpened), discardSignal)
			selector.AddReceive(workflow.GetSignalChannel(ctx, contracts.PRSynchronized), discardSignal)
			selector.AddReceive(workflow.GetSignalChannel(ctx, contracts.PRCICompleted), discardSignal)
			selector.AddReceive(workflow.GetSignalChannel(ctx, contracts.PRReviewSubmitted), discardSignal)
			selector.AddReceive(workflow.GetSignalChannel(ctx, contracts.PRClosed), discardSignal)
			selector.Select(ctx)
		}

		if ctx.Err() != nil {
			return end, fmt.Errorf("reconcile PR: %w", ctx.Err())
		}

		if poll == nil {
			// Keep subsequent polls anchored to the workflow start.
			elapsed := workflow.Now(ctx).Sub(pollStart)
			poll = workflow.NewTimer(ctx, reconcileInterval-elapsed%reconcileInterval)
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
		default:
			continue
		}

		execution := workflow.GetInfo(ctx).WorkflowExecution
		end.ReceiptID = ids.PRReceipt(contracts.PRWorkflowID(execution.ID), execution.RunID)
		end.HeadSHA = snapshot.HeadSHA
		logger.Info("pr_ended", "mode", skeleton, "receipt", end)

		return end, nil
	}
}
