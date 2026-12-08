// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

//nolint:exhaustruct_v5 // The fixture uses SDK defaults for unrelated options.
package hosthealth

import (
	"context"
	"io"
	"os"
	"path/filepath"
	"testing"
	"time"

	"go.temporal.io/sdk/testsuite"

	enumspb "go.temporal.io/api/enums/v1"
	sdk "go.temporal.io/sdk/client"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/exit"
)

const (
	pollTimeout = 30 * time.Second
	pollWait    = 50 * time.Millisecond
)

func TestRunPollsEachQueue(t *testing.T) {
	t.Parallel()

	var options testsuite.DevServerOptions

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = &sdk.Options{Namespace: Namespace}
	options.LogLevel = "error"

	server, err := testsuite.StartDevServer(t.Context(), options)
	if err != nil {
		t.Fatalf("start dev server: %v", err)
	}

	t.Cleanup(func() {
		stopErr := server.Stop()
		if stopErr != nil {
			t.Errorf("stop dev server: %v", stopErr)
		}
	})

	ctx, stop := context.WithCancel(t.Context())
	done := make(chan int, 1)

	go func() { done <- Run(ctx, []string{"-host", "a1", "-address", server.FrontendHostPort()}, io.Discard) }()

	// The shared queue's worker polls workflow tasks for local activities; the
	// host queue's worker has no workflow worker and polls activities.
	waitForPoller(t, server, SharedQueue, enumspb.TASK_QUEUE_TYPE_WORKFLOW)
	waitForPoller(t, server, HostQueue("a1"), enumspb.TASK_QUEUE_TYPE_ACTIVITY)

	stop()

	if got := <-done; got != exit.OK {
		t.Errorf("Run = %d, want %d", got, exit.OK)
	}
}

func waitForPoller(t *testing.T, server *testsuite.DevServer, queue string, kind enumspb.TaskQueueType) {
	t.Helper()

	deadline := time.Now().Add(pollTimeout)

	for {
		desc, err := server.Client().DescribeTaskQueue(t.Context(), queue, kind)
		if err == nil && len(desc.GetPollers()) > 0 {
			return
		}

		if time.Now().After(deadline) {
			t.Fatalf("no %s poller on %q: %v", kind, queue, err)
		}

		time.Sleep(pollWait)
	}
}
