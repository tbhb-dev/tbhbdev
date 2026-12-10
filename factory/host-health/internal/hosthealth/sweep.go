// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"time"

	"go.temporal.io/sdk/temporal"
	"go.temporal.io/sdk/workflow"
)

// Limits of one CheckHost activity as the sweep schedules it.
const (
	checkStartLimit = 20 * time.Second // How long the activity may wait for its host to pick it up.
	checkRunLimit   = 15 * time.Second // How long the activity may run once the host picked it up.
	checkActivity   = "CheckHost"
	sweepName       = "HostHealthSweep"
)

// Outcome is what one host answered, or why it did not answer.
type Outcome struct {
	Host    string
	Failure string // Empty when the host answered.
	Result  Result
}

// SweepResult holds one outcome for each host of the input, in input order.
type SweepResult struct {
	Outcomes []Outcome
}

// sweepOptions names the workflow type that the Schedule starts.
func sweepOptions() workflow.RegisterOptions {
	var options workflow.RegisterOptions

	options.Name = sweepName

	return options
}

// Sweep asks every host once, on that host's queue, and completes with each outcome.
// Each host stamps its own passes inside the activity, so the workflow records no metric.
// The worker registers it as the workflow type HostHealthSweep.
func Sweep(ctx workflow.Context, input Input) (SweepResult, error) {
	asks := make([]workflow.Future, len(input.Hosts))

	for slot, host := range input.Hosts {
		var options workflow.ActivityOptions

		options.TaskQueue = hostQueue + host
		options.ScheduleToStartTimeout, options.StartToCloseTimeout = checkStartLimit, checkRunLimit
		options.RetryPolicy = new(temporal.RetryPolicy)
		options.RetryPolicy.MaximumAttempts = 1
		asks[slot] = workflow.ExecuteActivity(workflow.WithActivityOptions(ctx, options), checkActivity, input)
	}

	outcomes := make([]Outcome, len(input.Hosts))

	for slot, host := range input.Hosts {
		outcomes[slot].Host = host

		err := asks[slot].Get(ctx, &outcomes[slot].Result)
		if err != nil {
			outcomes[slot].Failure = err.Error()
		}
	}

	return SweepResult{Outcomes: outcomes}, nil
}
