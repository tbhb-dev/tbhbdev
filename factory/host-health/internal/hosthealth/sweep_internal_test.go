// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/activity"
	"go.temporal.io/sdk/converter"
	"go.temporal.io/sdk/temporal"
	"go.temporal.io/sdk/testsuite"
	"go.temporal.io/sdk/worker"
	"google.golang.org/protobuf/proto"

	collectorpb "go.opentelemetry.io/proto/otlp/collector/metrics/v1"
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

func TestServeRunsChecksAndExportsStamps(t *testing.T) {
	t.Parallel()

	requests := make(chan []byte, 2)
	receiver := httptest.NewServer(http.HandlerFunc(func(resp http.ResponseWriter, req *http.Request) {
		body, err := io.ReadAll(req.Body)
		if err != nil || req.Method != http.MethodPost || req.URL.Path != "/v1/metrics" {
			resp.WriteHeader(http.StatusBadRequest)

			return
		}

		select {
		case requests <- body:
		default:
		}
	}))
	t.Cleanup(receiver.Close)

	server := devServer(t)

	const host = "127.0.0.1"

	health := freeAddress(t)
	args := []string{
		hostFlag, host, addressFlag, server.FrontendHostPort(), "--health-address", health,
		"--disk-mount", "/", "--disk-mount", "/", "--otel-endpoint", receiver.URL, "--otel-interval", "1h",
	}
	ctx, stop := context.WithCancel(t.Context())

	done := make(chan error, 1)
	go func() {
		defer close(done)

		done <- Run(ctx, args, t.Output(), t.Output())
	}()

	t.Cleanup(func() {
		stop()
		require.NoError(t, <-done)
	})
	require.Eventually(t, func() bool {
		return status(ctx, "http://"+health+"/readyz") == http.StatusOK
	}, pollTimeout, pollWait, "worker did not start polling")

	before := time.Now()
	start := new(sdk.StartWorkflowOptions)
	start.TaskQueue = taskQueue
	start.WorkflowExecutionTimeout = pollTimeout
	run, err := server.Client().ExecuteWorkflow(t.Context(), *start, sweepName, Input{Path: "/", Hosts: []string{host}})
	require.NoError(t, err)

	var result SweepResult

	require.NoError(t, run.Get(t.Context(), &result))
	require.Equal(t, []Outcome{{Host: host, Failure: "", Result: allOK()}}, result.Outcomes)

	stop()
	require.NoError(t, <-done)
	require.Len(t, requests, 1, "expected a metrics export after the sweep")
	assertStamps(t, <-requests, host, before)
}

func assertStamps(t *testing.T, body []byte, host string, before time.Time) {
	t.Helper()

	payload := new(collectorpb.ExportMetricsServiceRequest)
	require.NoError(t, proto.Unmarshal(body, payload))
	resource := payload.GetResourceMetrics()
	require.Len(t, resource, 1)
	scopes := resource[0].GetScopeMetrics()
	require.Len(t, scopes, 1)

	var checks []string

	for _, gauge := range scopes[0].GetMetrics() {
		if gauge.GetName() != lastOKName {
			continue
		}

		require.Equal(t, "s", gauge.GetUnit())

		for _, point := range gauge.GetGauge().GetDataPoints() {
			require.InDelta(t, seconds(before), point.GetAsDouble(), pollTimeout.Seconds())

			labels := map[string]string{}
			for _, label := range point.GetAttributes() {
				labels[label.GetKey()] = label.GetValue().GetStringValue()
			}

			require.Equal(t, host, labels[hostAttribute])
			checks = append(checks, labels[checkAttribute])
		}
	}

	require.ElementsMatch(t, []string{checkReachable, checkDisk, checkMemory}, checks)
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
