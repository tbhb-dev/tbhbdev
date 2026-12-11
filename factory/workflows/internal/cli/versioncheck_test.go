// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/testsuite"
	"go.temporal.io/sdk/worker"
	"go.temporal.io/sdk/workflow"

	sdk "go.temporal.io/sdk/client"
)

const (
	// unreachable is an address nothing listens on; a usage error must exit before dialing it.
	unreachable = "127.0.0.1:1"
	checkLeaf   = "version-check"
	addressFlag = "--address"
	deployment  = "factory-test"
	buildID     = "build-1"
)

// idle is a workflow that lets the test worker register its version.
func idle(workflow.Context) error { return nil }

// TestVersionCheckNeedsDeploymentFlags checks that a missing deployment name or build ID exits 2 before it connects.
func TestVersionCheckNeedsDeploymentFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		{checkLeaf, addressFlag, unreachable},
		{checkLeaf, addressFlag, unreachable, "--deployment-name", deployment},
		{checkLeaf, addressFlag, unreachable, "--build-id", buildID},
	} {
		code, out := run(t.Context(), args...)
		if code != 2 {
			t.Fatalf("%v exit %d, want 2: %s", args, code, out)
		}
	}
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

	require.Eventually(t, func() bool {
		_, promoteErr := handle.SetCurrentVersion(t.Context(), sdk.WorkerDeploymentSetCurrentVersionOptions{
			BuildID:                 buildID,
			ConflictToken:           nil,
			Identity:                "",
			IgnoreMissingTaskQueues: false,
			AllowNoPollers:          false,
		})

		return promoteErr == nil
	}, 20*time.Second, 200*time.Millisecond, "worker version never registered")

	require.Equal(t, 0, check(buildID), "current build")
	require.Equal(t, 1, check("other"), "another build")
}
