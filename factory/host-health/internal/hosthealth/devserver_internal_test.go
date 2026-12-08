// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"io"
	"net/http"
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

	server := startDevServer(t, "")

	ctx, stop := context.WithCancel(t.Context())
	done := make(chan int, 1)

	go func() {
		args := []string{"-host", "a1", "-address", server.FrontendHostPort(), "-health-address", freeAddr(t)}
		done <- Run(ctx, args, io.Discard)
	}()

	// The shared queue's worker polls workflow tasks for local activities; the
	// host queue's worker has no workflow worker and polls activities.
	waitForPoller(t, server, SharedQueue, enumspb.TASK_QUEUE_TYPE_WORKFLOW)
	waitForPoller(t, server, HostQueue("a1"), enumspb.TASK_QUEUE_TYPE_ACTIVITY)

	stop()

	if got := <-done; got != exit.OK {
		t.Errorf("Run = %d, want %d", got, exit.OK)
	}
}

func startDevServer(t *testing.T, address string) *testsuite.DevServer {
	t.Helper()

	var (
		client  sdk.Options
		options testsuite.DevServerOptions
	)

	client.Namespace, client.HostPort = Namespace, address

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = &client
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

	return server
}

func TestServeTurnsReadyOnceTheServerOpens(t *testing.T) {
	t.Parallel()

	address, healthAddr := freeAddr(t), freeAddr(t)
	ctx, stop := context.WithCancel(t.Context())
	done := make(chan int, 1)

	go func() {
		args := []string{"-host", "a1", "-address", address, "-health-address", healthAddr, "-retry", "50ms"}
		done <- Run(ctx, args, io.Discard)
	}()

	// The closed port keeps the worker alive but not ready.
	if got := get(t, healthAddr, "/readyz"); got != http.StatusServiceUnavailable {
		t.Errorf("GET /readyz with the server closed = %d, want %d", got, http.StatusServiceUnavailable)
	}

	if got := get(t, healthAddr, "/healthz"); got != http.StatusOK {
		t.Errorf("GET /healthz = %d, want %d", got, http.StatusOK)
	}

	startDevServer(t, address)

	deadline := time.Now().Add(pollTimeout)
	for get(t, healthAddr, "/readyz") != http.StatusOK {
		if time.Now().After(deadline) {
			t.Fatal("/readyz never turned ready")
		}

		time.Sleep(pollWait)
	}

	stop()

	if got := <-done; got != exit.OK {
		t.Errorf("Run = %d, want %d", got, exit.OK)
	}
}

// get returns the status of a GET on the health endpoint, retrying while the
// endpoint is still starting.
func get(t *testing.T, address, path string) int {
	t.Helper()

	deadline := time.Now().Add(pollTimeout)

	for {
		request, err := http.NewRequestWithContext(t.Context(), http.MethodGet, "http://"+address+path, nil)
		if err != nil {
			t.Fatal(err)
		}

		response, err := http.DefaultClient.Do(request)
		if err == nil {
			_ = response.Body.Close()

			return response.StatusCode
		}

		if time.Now().After(deadline) {
			t.Fatalf("GET %s: %v", path, err)
		}

		time.Sleep(pollWait)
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
