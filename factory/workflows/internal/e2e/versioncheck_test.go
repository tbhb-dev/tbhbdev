// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/testsuite"
	"go.temporal.io/sdk/worker"
	"go.temporal.io/sdk/workflow"

	sdk "go.temporal.io/sdk/client"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/cli"
)

const (
	checkLeaf   = "version-check"
	addressFlag = "--address"
	deployment  = "factory-test"
	buildID     = "build-1"
)

// idle is a workflow that lets the test worker register its version.
func idle(workflow.Context) error { return nil }

// run runs the CLI with no environment and returns its exit code and output.
func run(ctx context.Context, args ...string) (int, string) {
	var stdout, stderr bytes.Buffer

	code := cli.Run(ctx, args, &stdout, &stderr, func(string) string { return "" })

	return code, stdout.String() + stderr.String()
}

// promote makes the build the current version of the deployment once its worker has registered.
func promote(ctx context.Context, t *testing.T, handle sdk.WorkerDeploymentHandle, id string) {
	t.Helper()

	require.Eventually(t, func() bool {
		_, promoteErr := handle.SetCurrentVersion(ctx, sdk.WorkerDeploymentSetCurrentVersionOptions{
			BuildID:                 id,
			ConflictToken:           nil,
			Identity:                "",
			IgnoreMissingTaskQueues: false,
			AllowNoPollers:          false,
		})

		return promoteErr == nil
	}, 30*time.Second, 200*time.Millisecond, "worker version never registered")
}

// TestVersionCheckFollowsCurrentVersion runs the leaf against the Temporal dev server: it exits 0 only for the
// deployment's current build ID.
func TestVersionCheckFollowsCurrentVersion(t *testing.T) {
	t.Parallel()

	var options testsuite.DevServerOptions

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = new(sdk.Options)

	server, err := testsuite.StartDevServer(t.Context(), options)
	require.NoError(t, err)
	t.Cleanup(func() { require.NoError(t, server.Stop()) })

	var dial sdk.Options

	dial.HostPort = server.FrontendHostPort()

	rpc, err := sdk.DialContext(t.Context(), dial)
	require.NoError(t, err)

	defer rpc.Close()

	var workerOptions worker.Options

	workerOptions.DeploymentOptions = worker.DeploymentOptions{
		UseVersioning:             true,
		Version:                   worker.WorkerDeploymentVersion{DeploymentName: deployment, BuildID: buildID},
		DefaultVersioningBehavior: workflow.VersioningBehaviorAutoUpgrade,
	}

	poller := worker.New(rpc, "factory", workerOptions)
	poller.RegisterWorkflow(idle)
	require.NoError(t, poller.Start())
	t.Cleanup(poller.Stop)

	check := func(id string) int {
		code, _ := run(t.Context(), checkLeaf, addressFlag, dial.HostPort, "--deployment-name", deployment,
			"--build-id", id)

		return code
	}

	require.Equal(t, 1, check(buildID), "before the build is promoted")

	handle := rpc.WorkerDeploymentClient().GetHandle(deployment)

	promote(t.Context(), t, handle, buildID)

	require.Equal(t, 0, check(buildID), "current build")
	require.Equal(t, 1, check("other"), "another build")
}
