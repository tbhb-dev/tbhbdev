// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"
	"fmt"
	"strings"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/store"
)

// headEvent holds the fields of one delivery that time a head commit.
type headEvent struct {
	pullRequest                      pullRequest
	checkRun                         checkRun
	reviewState, reviewSHA, reviewAt string
}

// pushKey names the ledger record of a head commit's push. The record's
// UpdatedAt holds the push time.
func pushKey(repository, sha string) string { return repository + "\x00" + sha }

// recordHeadTiming remembers when a head commit was pushed and records the
// time from that push to the first check result, the first approval and the
// merge. A head whose push the service never saw has no time to record.
func (r *Recorder) recordHeadTiming(
	ctx context.Context, repository, event, action string, delivery headEvent,
) error {
	request := delivery.pullRequest

	switch {
	case event == "pull_request" && (action == "opened" || action == "synchronize"):
		pushed := parseTime(request.UpdatedAt)
		if request.Head.SHA == "" || pushed.IsZero() {
			return nil
		}

		err := r.ledger.PutReviewPR(pushKey(repository, request.Head.SHA), store.ReviewPR{UpdatedAt: pushed})
		if err != nil {
			return fmt.Errorf("record push time: %w", err)
		}

		return nil
	case event == "pull_request" && action == actionClosed && request.Merged:
		return r.recordHeadTime(ctx, repository, request.Head.SHA, "merge", parseTime(request.MergedAt))
	case event == "check_run" && action == actionCompleted && delivery.checkRun.Name == "conclusion":
		run := delivery.checkRun

		return r.recordHeadTime(ctx, repository, run.HeadSHA, "result", parseTime(run.CompletedAt))
	case event == "pull_request_review" && action == "submitted" && strings.EqualFold(delivery.reviewState, "approved"):
		return r.recordHeadTime(ctx, repository, delivery.reviewSHA, "approval", parseTime(delivery.reviewAt))
	default:
		return nil
	}
}

// recordHeadTime records one stage of a head commit once, from its push to end.
func (r *Recorder) recordHeadTime(
	ctx context.Context, repository, sha, stage string, end time.Time,
) error {
	if sha == "" || end.IsZero() {
		return nil
	}

	pushed, found, err := r.ledger.ReviewPR(pushKey(repository, sha))
	if err != nil {
		return fmt.Errorf("read push time: %w", err)
	}

	if !found || end.Before(pushed.UpdatedAt) {
		return nil
	}

	skip, err := r.checkEligibility(end, false)
	if err != nil || skip != "" {
		return err
	}

	claimed, err := r.claim(ctx, pushKey(repository, sha)+"\x00push_"+stage)
	if err != nil {
		return fmt.Errorf("claim %s time: %w", stage, err)
	}

	if !claimed {
		return nil
	}

	seconds := end.Sub(pushed.UpdatedAt).Seconds()
	r.headPush.Record(ctx, seconds, metric.WithAttributes(
		attribute.String("repository", repository), attribute.String("stage", stage)))
	r.log.InfoContext(ctx, "head timing", "repository", repository,
		"head_sha", cleanText(sha, logTextLimit), "stage", stage, "seconds", seconds)

	return nil
}
