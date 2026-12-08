// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"io"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/testsuite"

	enumspb "go.temporal.io/api/enums/v1"
	sdk "go.temporal.io/sdk/client"
)

const (
	pollTimeout = 30 * time.Second
	pollWait    = 50 * time.Millisecond
)

func TestRunPollsSharedQueue(t *testing.T) {
	t.Parallel()

	var (
		client  sdk.Options
		options testsuite.DevServerOptions
	)

	client.Namespace = namespace

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = &client
	server, err := testsuite.StartDevServer(t.Context(), options)
	require.NoError(t, err, "start dev server")

	t.Cleanup(func() { require.NoError(t, server.Stop(), "stop dev server") })

	ctx, stop := context.WithCancel(t.Context())
	done := make(chan int, 1)

	go func() { done <- Run(ctx, []string{"-address", server.FrontendHostPort()}, io.Discard) }()

	require.Eventually(t, func() bool {
		desc, describeErr := server.Client().DescribeTaskQueue(ctx, taskQueue, enumspb.TASK_QUEUE_TYPE_WORKFLOW)

		return describeErr == nil && len(desc.GetPollers()) != 0
	}, pollTimeout, pollWait, "no workflow poller on %q", taskQueue)

	stop()

	require.Equal(t, exitOK, <-done)
}
