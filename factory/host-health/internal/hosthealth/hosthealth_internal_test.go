// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"strings"
	"testing"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/exit"
)

const hostFlag = "-host"

func TestWorkerOptions(t *testing.T) {
	t.Parallel()

	shared, host := sharedOptions(), hostOptions()

	if !shared.LocalActivityWorkerOnly || shared.DisableWorkflowWorker {
		t.Errorf("shared queue options = %+v, want local activities only", shared)
	}

	if !host.DisableWorkflowWorker || host.LocalActivityWorkerOnly {
		t.Errorf("host queue options = %+v, want no workflow worker", host)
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
