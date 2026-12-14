// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package events_test

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/events"
)

func TestPRGitHubEventNames(t *testing.T) {
	t.Parallel()

	for want, got := range map[string]events.Name{
		"pull_request": events.PullRequest, "check_run": events.CheckRun, "pull_request_review": events.PullRequestReview,
	} {
		if got != events.Name(want) {
			t.Errorf("event name = %q, want %q", got, want)
		}
	}
}
