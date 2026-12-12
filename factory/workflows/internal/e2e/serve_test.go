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

// TestServeRunsTheWorkerThenDrainsOnSIGTERM starts serve against the Temporal dev server: /healthz turns 200, the
// deployment's build can be promoted and version-check passes, and SIGTERM ends the run with exit 0 in time.
func TestServeRunsTheWorkerThenDrainsOnSIGTERM(t *testing.T) {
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

	handle := rpc.WorkerDeploymentClient().GetHandle(deployment)

	require.Eventually(t, func() bool {
		_, promoteErr := handle.SetCurrentVersion(t.Context(), sdk.WorkerDeploymentSetCurrentVersionOptions{
			BuildID:                 buildID,
			ConflictToken:           nil,
			Identity:                "",
			IgnoreMissingTaskQueues: false,
			AllowNoPollers:          false,
		})

		return promoteErr == nil
	}, 30*time.Second, 200*time.Millisecond, "the serve worker never registered its version")

	code, out := run(t.Context(), checkLeaf, addressFlag, dial.HostPort, "--deployment-name", deployment,
		"--build-id", buildID)
	require.Equal(t, 0, code, out)

	require.NoError(t, syscall.Kill(os.Getpid(), syscall.SIGTERM))

	select {
	case code = <-exited:
		require.Equal(t, 0, code, "serve exit after SIGTERM")
	case <-time.After(drainWindow):
		t.Fatal("serve did not exit within the drain window after SIGTERM")
	}
}
