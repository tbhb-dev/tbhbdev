// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"bufio"
	"context"
	"io"
	"strings"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/exit"
)

const hostFlag = "-host"

func TestWorkerOptions(t *testing.T) {
	t.Parallel()

	shared, host := sharedOptions(nil), hostOptions(nil)

	if !shared.LocalActivityWorkerOnly || shared.DisableWorkflowWorker {
		t.Errorf("shared queue options = %+v, want local activities only", shared)
	}

	if !host.DisableWorkflowWorker || host.LocalActivityWorkerOnly {
		t.Errorf("host queue options = %+v, want no workflow worker", host)
	}

	if shared.WorkerStopTimeout != 25*time.Second || host.WorkerStopTimeout != 25*time.Second {
		t.Errorf("stop timeouts = %s, %s, want 25s", shared.WorkerStopTimeout, host.WorkerStopTimeout)
	}

	if got := HostQueue("a1"); got != "host-health-a1" {
		t.Errorf("HostQueue = %q", got)
	}
}

func TestRunRejectsBadFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{nil, {hostFlag, ""}, {hostFlag, "a", "extra"}, {"-nope"}} {
		if got := Run(t.Context(), args, &strings.Builder{}); got != exit.Usage {
			t.Errorf("Run(%q) = %d, want %d", args, got, exit.Usage)
		}
	}
}

func TestRunRetriesWithFreshWorkersWhileUnreachable(t *testing.T) {
	t.Parallel()

	ctx, stop := context.WithCancel(t.Context())
	defer stop()

	reader, stderr := io.Pipe()
	logs := bufio.NewScanner(reader)
	done := make(chan int, 1)

	go func() {
		// Nothing listens on port 1.
		done <- Run(ctx, []string{hostFlag, "a", "-address", "127.0.0.1:1", "-retry", "10ms"}, stderr)

		_ = stderr.Close()
	}()

	// Start is memoized, so a second retry log means a second set of workers.
	for range 2 {
		if !logs.Scan() || !strings.Contains(logs.Text(), "retrying") {
			t.Fatalf("no retry log: %q, %v", logs.Text(), logs.Err())
		}
	}

	stop()

	for logs.Scan() {
		continue
	}

	if got := <-done; got != exit.OK {
		t.Errorf("Run = %d, want %d", got, exit.OK)
	}
}
