// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/testsuite"

	sdk "go.temporal.io/sdk/client"
)

// drainWindow is the serve drain timeout plus slack.
const drainWindow = 30 * time.Second

type runningServe struct {
	client sdk.Client
	exited <-chan int
}

func startServe(ctx context.Context, t *testing.T) runningServe {
	t.Helper()

	var options testsuite.DevServerOptions

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = new(sdk.Options)

	server, err := testsuite.StartDevServer(ctx, options)
	require.NoError(t, err)
	t.Cleanup(func() { require.NoError(t, server.Stop()) })

	var lc net.ListenConfig

	listener, err := lc.Listen(ctx, "tcp", "127.0.0.1:0")
	require.NoError(t, err)

	listen := listener.Addr().String()

	require.NoError(t, listener.Close())

	exited := make(chan int, 1)

	go func() {
		code, _ := run(ctx, "serve", "--listen", listen, addressFlag, server.FrontendHostPort(),
			"--deployment-name", deployment)
		exited <- code
	}()

	require.Eventually(t, func() bool {
		req, reqErr := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+listen+"/healthz", nil)
		require.NoError(t, reqErr)

		resp, doErr := http.DefaultClient.Do(req)
		if doErr != nil {
			return false
		}

		defer func() { require.NoError(t, resp.Body.Close()) }()

		return resp.StatusCode == http.StatusOK
	}, 30*time.Second, 100*time.Millisecond, "/healthz never answered 200")

	var dial sdk.Options

	dial.HostPort = server.FrontendHostPort()

	rpc, err := sdk.DialContext(ctx, dial)
	require.NoError(t, err)
	t.Cleanup(rpc.Close)

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+listen+"/version", nil)
	require.NoError(t, err)

	resp, err := http.DefaultClient.Do(req)
	require.NoError(t, err)

	defer func() { require.NoError(t, resp.Body.Close()) }()

	require.Equal(t, http.StatusOK, resp.StatusCode)

	body, err := io.ReadAll(resp.Body)
	require.NoError(t, err)

	build := strings.TrimSpace(string(body))
	promote(ctx, t, rpc.WorkerDeploymentClient().GetHandle(deployment), build)

	code, out := run(ctx, checkLeaf, addressFlag, dial.HostPort, "--deployment-name", deployment,
		"--build-id", build)
	require.Equal(t, 0, code, out)

	return runningServe{client: rpc, exited: exited}
}

func requireCleanExit(t *testing.T, exited <-chan int) {
	t.Helper()

	select {
	case code := <-exited:
		require.Equal(t, 0, code, "serve exit code")
	case <-time.After(drainWindow):
		t.Fatal("serve did not exit within the drain window")
	}
}

// TestServeRunsTheWorkerThenDrainsOnSIGTERM checks admission and expects a clean exit after SIGTERM.
func TestServeRunsTheWorkerThenDrainsOnSIGTERM(t *testing.T) {
	t.Parallel()

	ctx, stop := signal.NotifyContext(t.Context(), syscall.SIGTERM)
	defer stop()

	serve := startServe(ctx, t)

	var admission sdk.StartActivityOptions

	admission.ID = "admit-pr"
	admission.TaskQueue = "factory"
	admission.ScheduleToCloseTimeout = 10 * time.Second

	decision, err := serve.client.ExecuteActivity(t.Context(), admission, "Decide", map[string]any{
		"Repo":   "example/widgets",
		"Number": 42,
		"Author": "tbhb-dev-renovate[bot]",
		"IsBot":  true,
	})
	require.NoError(t, err)

	var admitted bool

	require.NoError(t, decision.Get(t.Context(), &admitted))
	require.True(t, admitted, "Renovate is admitted at zero human share")

	require.NoError(t, syscall.Kill(os.Getpid(), syscall.SIGTERM))
	requireCleanExit(t, serve.exited)
}

func TestServeRecordsWorkflowInputs(t *testing.T) {
	t.Parallel()

	serve := startServe(t.Context(), t)
	t.Cleanup(func() { requireCleanExit(t, serve.exited) })

	for _, route := range []struct {
		workflowType string
		signalName   string
	}{
		{"Issue", "issue_opened"},
		{"PR", "pr_opened"},
		{"Plan", "plan_opened"},
	} {
		t.Run(route.workflowType, func(t *testing.T) {
			t.Parallel()

			var start sdk.StartWorkflowOptions

			start.ID = "record-" + route.workflowType
			start.TaskQueue = "factory"
			start.WorkflowExecutionTimeout = 10 * time.Second

			input := json.RawMessage(`{
				"provider":"github","event":"issues","delivery":"delivery-1","repository":"example/widgets",
				"received_at":"2026-01-02T03:04:05Z","rule":"issue-open","seq":42,
				"fields":{"number":"12"},"fields_dropped":["body"]
			}`)

			runCtx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
			defer cancel()

			execution, err := serve.client.SignalWithStartWorkflow(
				runCtx,
				start.ID,
				route.signalName,
				input,
				start,
				route.workflowType,
			)
			require.NoError(t, err)

			var result json.RawMessage

			require.NoError(t, execution.Get(runCtx, &result))
			require.JSONEq(t, string(input), string(result))

			history := serve.client.GetWorkflowHistory(
				runCtx, execution.GetID(), execution.GetRunID(), false, 0,
			)
			for history.HasNext() {
				event, historyErr := history.Next()
				require.NoError(t, historyErr)
				require.Nil(t, event.GetActivityTaskScheduledEventAttributes())
				require.Nil(t, event.GetMarkerRecordedEventAttributes())
				require.Nil(t, event.GetStartChildWorkflowExecutionInitiatedEventAttributes())
				require.Nil(t, event.GetSignalExternalWorkflowExecutionInitiatedEventAttributes())
			}
		})
	}
}
