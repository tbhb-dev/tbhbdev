// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"errors"
	"fmt"
	"io"
	"slices"
	"time"

	"go.temporal.io/sdk/converter"
	"go.temporal.io/sdk/temporal"

	commonpb "go.temporal.io/api/common/v1"
	enumspb "go.temporal.io/api/enums/v1"
	sdk "go.temporal.io/sdk/client"
)

const (
	scheduleID      = "host-health-sweep"
	sweepInterval   = time.Minute
	sweepRunTimeout = 50 * time.Second
)

var errForeignAction = errors.New("the schedule does not start a workflow with one input")

// applySchedule upserts the Schedule so that it starts the sweep for input every minute.
// It prints each host that the previous Schedule listed and the input does not.
func applySchedule(ctx context.Context, rpc sdk.Client, input Input, stdout io.Writer) error {
	action, spec := new(sdk.ScheduleWorkflowAction), new(sdk.ScheduleSpec)
	action.ID, action.Workflow, action.Args = scheduleID, sweepName, []any{input}
	action.TaskQueue, action.WorkflowRunTimeout = taskQueue, sweepRunTimeout

	var every sdk.ScheduleIntervalSpec

	every.Every = sweepInterval
	spec.Intervals = []sdk.ScheduleIntervalSpec{every}

	var options sdk.ScheduleOptions

	options.ID, options.Action, options.Spec = scheduleID, action, *spec
	options.Overlap = enumspb.SCHEDULE_OVERLAP_POLICY_SKIP

	_, err := rpc.ScheduleClient().Create(ctx, options)
	if err == nil {
		return nil
	}

	if !errors.Is(err, temporal.ErrScheduleAlreadyRunning) {
		return fmt.Errorf("create the schedule: %w", err)
	}

	var removed []string

	update := func(current sdk.ScheduleUpdateInput) (*sdk.ScheduleUpdate, error) {
		var previous []string

		previous, err = previousHosts(current.Description.Schedule.Action)
		if err != nil {
			return nil, err
		}

		removed = removed[:0]

		for _, host := range previous {
			if !slices.Contains(input.Hosts, host) {
				removed = append(removed, host)
			}
		}

		next := current.Description.Schedule
		next.Action, next.Spec = action, spec

		next.Policy = new(sdk.SchedulePolicies)
		next.Policy.Overlap = enumspb.SCHEDULE_OVERLAP_POLICY_SKIP

		var updated sdk.ScheduleUpdate

		updated.Schedule = &next

		return &updated, nil
	}

	err = rpc.ScheduleClient().GetHandle(ctx, scheduleID).Update(ctx, sdk.ScheduleUpdateOptions{DoUpdate: update})
	if err != nil {
		return fmt.Errorf("update the schedule: %w", err)
	}

	for _, host := range removed {
		_, err = fmt.Fprintf(stdout, "removed %s\n", host)
		if err != nil {
			return fmt.Errorf("print the removed hosts: %w", err)
		}
	}

	return nil
}

// previousHosts reads the hosts from the input of a Schedule that applySchedule wrote.
func previousHosts(action sdk.ScheduleAction) ([]string, error) {
	start, isStart := action.(*sdk.ScheduleWorkflowAction)
	if !isStart || len(start.Args) != 1 {
		return nil, errForeignAction
	}

	payload, isPayload := start.Args[0].(*commonpb.Payload)
	if !isPayload {
		return nil, errForeignAction
	}

	var input Input

	err := converter.GetDefaultDataConverter().FromPayload(payload, &input)
	if err != nil {
		return nil, fmt.Errorf("decode the schedule input: %w", err)
	}

	return input.Hosts, nil
}
