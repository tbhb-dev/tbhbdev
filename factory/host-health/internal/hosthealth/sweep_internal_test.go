// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/activity"
	"go.temporal.io/sdk/converter"
	"go.temporal.io/sdk/temporal"
	"go.temporal.io/sdk/testsuite"
	"go.temporal.io/sdk/worker"

	commonpb "go.temporal.io/api/common/v1"
	enumspb "go.temporal.io/api/enums/v1"
	historypb "go.temporal.io/api/history/v1"
	sdk "go.temporal.io/sdk/client"
)

func allOK() Result { return Result{StatusOK, StatusOK, StatusOK} }

func none() Result {
	var result Result

	return result
}

func named() activity.RegisterOptions {
	var options activity.RegisterOptions

	options.Name = checkActivity

	return options
}

func newOptions() worker.Options {
	var options worker.Options

	return options
}

var errNobody = errors.New("nobody picked it up")

func devServer(t *testing.T) *testsuite.DevServer {
	t.Helper()

	var options testsuite.DevServerOptions

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = new(sdk.Options)
	options.ClientOptions.Namespace = namespace
	server, err := testsuite.StartDevServer(t.Context(), options)
	require.NoError(t, err, "start dev server")

	t.Cleanup(func() { require.NoError(t, server.Stop(), "stop dev server") })

	return server
}

func TestSweepReturnsEachHostOutcome(t *testing.T) {
	t.Parallel()

	var suite testsuite.WorkflowTestSuite

	env := suite.NewTestWorkflowEnvironment()
	env.RegisterActivityWithOptions(func(context.Context, Input) (Result, error) {
		return allOK(), nil
	}, named())

	env.ExecuteWorkflow(Sweep, Input{Path: dataPath, Hosts: []string{"a", "b"}})
	require.NoError(t, env.GetWorkflowError())

	var result SweepResult

	require.NoError(t, env.GetWorkflowResult(&result))
	require.Equal(t, SweepResult{Outcomes: []Outcome{
		{Host: "a", Failure: "", Result: allOK()},
		{Host: "b", Failure: "", Result: allOK()},
	}}, result)
}

func TestSweepCompletesWhenAHostNeverPicksUp(t *testing.T) {
	t.Parallel()

	var suite testsuite.WorkflowTestSuite

	env := suite.NewTestWorkflowEnvironment()
	env.RegisterActivityWithOptions(func(ctx context.Context, _ Input) (Result, error) {
		if activity.GetInfo(ctx).TaskQueue == hostQueue+"b" {
			return none(), temporal.NewTimeoutError(enumspb.TIMEOUT_TYPE_SCHEDULE_TO_START, errNobody)
		}

		return allOK(), nil
	}, named())

	env.ExecuteWorkflow(Sweep, Input{Path: dataPath, Hosts: []string{"a", "b"}})
	require.NoError(t, env.GetWorkflowError())

	var result SweepResult

	require.NoError(t, env.GetWorkflowResult(&result))
	require.Len(t, result.Outcomes, 2)
	require.Empty(t, result.Outcomes[0].Failure)
	require.Equal(t, "b", result.Outcomes[1].Host)
	require.Contains(t, result.Outcomes[1].Failure, "ScheduleToStart")
	require.Zero(t, result.Outcomes[1].Result)
}

func TestSweepSurvivesAWorkerKilledAfterPickup(t *testing.T) {
	t.Parallel()

	server := devServer(t)
	picked, release := make(chan struct{}), make(chan struct{})

	t.Cleanup(func() { close(release) })

	var options sdk.Options

	options.HostPort, options.Namespace = server.FrontendHostPort(), namespace
	doomed, err := sdk.Dial(options)
	require.NoError(t, err)

	live := worker.New(server.Client(), hostQueue+"up", newOptions())
	live.RegisterActivityWithOptions(func(context.Context, Input) (Result, error) {
		return allOK(), nil
	}, named())

	hanging := worker.New(doomed, hostQueue+"gone", newOptions())
	hanging.RegisterActivityWithOptions(func(context.Context, Input) (Result, error) {
		close(picked)
		<-release

		return none(), nil
	}, named())

	flow := worker.New(server.Client(), taskQueue, newOptions())
	flow.RegisterWorkflowWithOptions(Sweep, sweepOptions())

	for _, started := range []worker.Worker{live, hanging, flow} {
		require.NoError(t, started.Start())
		t.Cleanup(started.Stop)
	}

	var start sdk.StartWorkflowOptions

	start.ID, start.TaskQueue = "sweep", taskQueue
	run, err := server.Client().ExecuteWorkflow(
		t.Context(), start, sweepName, Input{Path: dataPath, Hosts: []string{"up", "gone"}},
	)
	require.NoError(t, err)

	<-picked

	// The worker is gone for good: its client closes, so it can never report the activity.
	doomed.Close()

	var result SweepResult

	require.NoError(t, run.Get(t.Context(), &result))
	require.Empty(t, result.Outcomes[0].Failure)
	require.Equal(t, "gone", result.Outcomes[1].Host)
	require.Contains(t, result.Outcomes[1].Failure, "StartToClose")

	history := new(historypb.History)
	iter := server.Client().GetWorkflowHistory(
		t.Context(), run.GetID(), run.GetRunID(), false, enumspb.HISTORY_EVENT_FILTER_TYPE_ALL_EVENT,
	)

	for iter.HasNext() {
		event, nextErr := iter.Next()
		require.NoError(t, nextErr)

		history.Events = append(history.Events, event)

		scheduled := event.GetActivityTaskScheduledEventAttributes()
		if scheduled == nil {
			continue
		}

		require.Equal(t, checkStartLimit, scheduled.GetScheduleToStartTimeout().AsDuration())
		require.Equal(t, checkRunLimit, scheduled.GetStartToCloseTimeout().AsDuration())
		require.Equal(t, int32(1), scheduled.GetRetryPolicy().GetMaximumAttempts())
		require.Equal(t, []string{"up", "gone"}, scheduledHosts(t, scheduled.GetInput()))
	}

	replayer := worker.NewWorkflowReplayer()
	replayer.RegisterWorkflowWithOptions(Sweep, sweepOptions())
	require.NoError(t, replayer.ReplayWorkflowHistory(nil, history))
}

// scheduledHosts decodes the host list of an activity input.
func scheduledHosts(t *testing.T, payloads *commonpb.Payloads) []string {
	t.Helper()

	var input Input

	require.NoError(t, converter.GetDefaultDataConverter().FromPayloads(payloads, &input))

	return input.Hosts
}
