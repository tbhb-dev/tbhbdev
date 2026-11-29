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

// pushRecords keeps the push time of each head commit. The store satisfies it.
type pushRecords interface {
	// ReviewPR reads the record under a key. It returns false when absent.
	ReviewPR(key string) (store.ReviewPR, bool, error)
	// PutReviewPR keeps the later time of each field under a key.
	PutReviewPR(key string, record store.ReviewPR) error
}

// longDurationBuckets are the bucket bounds in seconds for times that run to days.
var longDurationBuckets = []float64{
	60, 300, 600, 900, 1800, 3600, 7200, 14400, 28800,
	86400, 172800, 259200, 345600, 432000, 518400, 604800, 1209600, 2592000,
}

// headEvent holds the fields of one delivery that time a head commit.
//
//nolint:tagliatelle // GitHub uses these field names.
type headEvent struct {
	Action      string      `json:"action"`
	CheckRun    checkRun    `json:"check_run"`
	PullRequest pullRequest `json:"pull_request"`
	Review      struct {
		State       string `json:"state"`
		CommitID    string `json:"commit_id"`
		SubmittedAt string `json:"submitted_at"`
	} `json:"review"`
}

// pullRequest is the part of a pull request that the recorder reads.
//
//nolint:tagliatelle // GitHub uses these field names.
type pullRequest struct {
	Body      string `json:"body"`
	NodeID    string `json:"node_id"`
	CreatedAt string `json:"created_at"`
	MergedAt  string `json:"merged_at"`
	ClosedAt  string `json:"closed_at"`
	UpdatedAt string `json:"updated_at"`
	Head      struct {
		SHA string `json:"sha"`
	} `json:"head"`
	Merged bool `json:"merged"`
}

func newHeadPush(meter metric.Meter) (metric.Float64Histogram, error) {
	histogram, err := meter.Float64Histogram("github.pr.head.push_seconds", metric.WithUnit("s"),
		metric.WithExplicitBucketBoundaries(longDurationBuckets...))
	if err != nil {
		return nil, fmt.Errorf("create github.pr.head.push_seconds histogram: %w", err)
	}

	return histogram, nil
}

// pushKey names the ledger record of a head commit's push. The record's
// UpdatedAt holds the push time.
func pushKey(repository, sha string) string { return repository + "\x00" + sha }

// recordHeadTiming remembers when a head commit was pushed and records the
// time from that push to the first check result, the first approval and the
// merge. A head whose push the service never saw has no time to record.
func (r *Recorder) recordHeadTiming(
	ctx context.Context, repository, event string, delivery headEvent,
) error {
	request, action, review := delivery.PullRequest, delivery.Action, delivery.Review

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
	case event == "check_run" && action == actionCompleted && delivery.CheckRun.Name == "conclusion":
		run := delivery.CheckRun

		return r.recordHeadTime(ctx, repository, run.HeadSHA, "result", parseTime(run.CompletedAt))
	case event == "pull_request_review" && action == "submitted" && strings.EqualFold(review.State, "approved"):
		return r.recordHeadTime(ctx, repository, review.CommitID, "approval", parseTime(review.SubmittedAt))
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
