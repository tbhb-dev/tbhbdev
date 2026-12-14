// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/testsuite"

	sdk "go.temporal.io/sdk/client"
)

// drainWindow is the serve drain timeout plus slack.
const drainWindow = 30 * time.Second

// TestServeRunsTheWorkerThenDrainsOnSIGTERM starts serve against the Temporal dev server, promotes the build,
// checks that it can decide PR admission, and expects a clean exit after SIGTERM.
func TestServeRunsTheWorkerThenDrainsOnSIGTERM(t *testing.T) {
	t.Parallel()

	var options testsuite.DevServerOptions

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = new(sdk.Options)

	server, err := testsuite.StartDevServer(t.Context(), options)
	require.NoError(t, err)
	t.Cleanup(func() { require.NoError(t, server.Stop()) })

	var lc net.ListenConfig

	listener, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	require.NoError(t, err)

	listen := listener.Addr().String()

	require.NoError(t, listener.Close())

	ctx, stop := signal.NotifyContext(t.Context(), syscall.SIGTERM)
	defer stop()

	exited := make(chan int, 1)

	go func() {
		code, _ := run(ctx, "serve", "--listen", listen, addressFlag, server.FrontendHostPort(),
			"--deployment-name", deployment, "--build-id", buildID)
		exited <- code
	}()

	require.Eventually(t, func() bool {
		req, reqErr := http.NewRequestWithContext(t.Context(), http.MethodGet, "http://"+listen+"/healthz", nil)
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

	rpc, err := sdk.DialContext(t.Context(), dial)
	require.NoError(t, err)

	defer rpc.Close()

	promote(t, rpc.WorkerDeploymentClient().GetHandle(deployment))

	code, out := run(t.Context(), checkLeaf, addressFlag, dial.HostPort, "--deployment-name", deployment,
		"--build-id", buildID)
	require.Equal(t, 0, code, out)

	var admission sdk.StartActivityOptions

	admission.ID = "admit-pr"
	admission.TaskQueue = "factory"
	admission.ScheduleToCloseTimeout = 10 * time.Second

	decision, err := rpc.ExecuteActivity(t.Context(), admission, "Decide", map[string]any{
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

	select {
	case code = <-exited:
		require.Equal(t, 0, code, "serve exit after SIGTERM")
	case <-time.After(drainWindow):
		t.Fatal("serve did not exit within the drain window after SIGTERM")
	}
}
