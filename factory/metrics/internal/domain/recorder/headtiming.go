// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
	"go.opentelemetry.io/otel/trace"

	"github.com/tbhb-dev/tbhbdev/factory/metrics/internal/adapters/store"
)

// PushRecords keeps push and stage times for head commits. The store satisfies it.
type PushRecords interface {
	// ReviewPR reads the record under a key. It returns false when absent.
	ReviewPR(key string) (store.ReviewPR, bool, error)
	// PutReviewPR keeps the later time of each field under a key.
	PutReviewPR(key string, record store.ReviewPR) error
}

// longDurationBuckets returns the bucket bounds in seconds for times that run to days.
func longDurationBuckets() []float64 {
	return []float64{
		60, 300, 600, 900, 1800, 3600, 7200, 14400, 28800,
		86400, 172800, 259200, 345600, 432000, 518400, 604800, 1209600, 2592000,
	}
}

// deliveryBody is the part of a delivery that every event shares.
type deliveryBody struct {
	headEvent

	Repository struct {
		FullName      string `json:"full_name"`      //nolint:tagliatelle // GitHub uses this field name.
		DefaultBranch string `json:"default_branch"` //nolint:tagliatelle // GitHub uses this field name.
	} `json:"repository"`
	WorkflowJob json.RawMessage `json:"workflow_job"` //nolint:tagliatelle // GitHub uses this field name.
	// Issue uses the issue and pull request fields shared by the recorder.
	Issue pullRequest `json:"issue"`
}

// headEvent holds the fields of one delivery that time a head commit.
//
//nolint:tagliatelle // GitHub uses these field names.
type headEvent struct {
	Review struct {
		State       string `json:"state"`
		CommitID    string `json:"commit_id"`
		SubmittedAt string `json:"submitted_at"`
	} `json:"review"`
	Action      string      `json:"action"`
	CheckRun    checkRun    `json:"check_run"`
	PullRequest pullRequest `json:"pull_request"`
}

// pullRequest holds the fields the recorder reads from a pull request or issue.
//
//nolint:tagliatelle // GitHub uses these field names.
type pullRequest struct {
	Head struct {
		SHA string `json:"sha"`
	} `json:"head"`
	Type struct {
		Name string `json:"name"`
	} `json:"type"`
	Body           string `json:"body"`
	NodeID         string `json:"node_id"`
	MergeCommitSHA string `json:"merge_commit_sha"`
	UpdatedAt      string `json:"updated_at"`
	MergedAt       string `json:"merged_at"`
	ClosedAt       string `json:"closed_at"`
	CreatedAt      string `json:"created_at"`
	Merged         bool   `json:"merged"`
}

func closedFromWebhook(repository string, request pullRequest) ClosedPR {
	var closed ClosedPR

	closed.Repository, closed.NodeID, closed.Body = repository, request.NodeID, request.Body
	closed.MergeCommitSHA = request.MergeCommitSHA
	closed.CreatedAt, closed.MergedAt = parseTime(request.CreatedAt), parseTime(request.MergedAt)
	closed.EndedAt, closed.EndedState, closed.Merged = parseTime(
		request.ClosedAt,
	), actionClosed, request.Merged

	if request.Merged {
		closed.EndedState = "merged"
	}

	return closed
}

// pushKey names the ledger record of a head commit's push. The record's
// UpdatedAt holds the push time.
func pushKey(repository, sha string) string { return repository + "\x00" + sha }

// recordPush remembers when a head commit was pushed.
func (r *Recorder) recordPush(ctx context.Context, repository string, request pullRequest) error {
	pushed := parseTime(request.UpdatedAt)
	if request.Head.SHA == "" || pushed.IsZero() {
		return nil
	}

	err := r.pushRecords.PutReviewPR(pushKey(repository, request.Head.SHA),
		store.ReviewPR{ReadyAt: time.Time{}, UpdatedAt: pushed})
	if err != nil {
		return fmt.Errorf("record push time: %w", err)
	}

	return r.drainPending(ctx, repository, request.Head.SHA, pushed)
}

// drainPending records the stages that reached the recorder before the push.
func (r *Recorder) drainPending(
	ctx context.Context, repository, sha string, pushed time.Time,
) error {
	for _, stage := range headStages() {
		waiting, found, err := r.pushRecords.ReviewPR(pendingKey(repository, sha, stage))
		if err != nil {
			return fmt.Errorf("read pending %s time: %w", stage, err)
		}

		if !found {
			continue
		}

		err = r.measureHeadTime(ctx, repository, sha, stage, pushed, waiting.UpdatedAt)
		if err != nil {
			return err
		}
	}

	return nil
}

// headStages lists the stages that a head commit is timed through.
func headStages() []string { return []string{"result", "approval", "merge"} }

// pendingKey names the ledger record of a stage that arrived before its push.
// The record's UpdatedAt holds the end of the stage.
func pendingKey(repository, sha, stage string) string {
	return pushKey(repository, sha) + "\x00pending_" + stage
}

// recordHeadTiming remembers when a head commit was pushed and records the
// time from that push to the first check result, the first approval and the
// merge. A head whose push the service never saw has no time to record.
func (r *Recorder) recordHeadTiming(
	ctx context.Context, repository, event string, delivery headEvent,
) error {
	request, action, review := delivery.PullRequest, delivery.Action, delivery.Review

	switch {
	case event == eventPullRequest && (action == "opened" || action == "synchronize"):
		return r.recordPush(ctx, repository, request)
	case event == eventPullRequest && action == actionClosed && request.Merged:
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
// A stage that arrives before its push waits in the ledger until the push comes.
func (r *Recorder) recordHeadTime(
	ctx context.Context, repository, sha, stage string, end time.Time,
) error {
	if sha == "" || end.IsZero() {
		return nil
	}

	pushed, found, err := r.pushRecords.ReviewPR(pushKey(repository, sha))
	if err != nil {
		return fmt.Errorf("read push time: %w", err)
	}

	if !found {
		return r.keepPending(repository, sha, stage, end)
	}

	return r.measureHeadTime(ctx, repository, sha, stage, pushed.UpdatedAt, end)
}

// keepPending remembers the first end of a stage whose push has not arrived.
func (r *Recorder) keepPending(repository, sha, stage string, end time.Time) error {
	key := pendingKey(repository, sha, stage)

	_, found, err := r.pushRecords.ReviewPR(key)
	if err != nil {
		return fmt.Errorf("read pending %s time: %w", stage, err)
	}

	if found {
		return nil
	}

	err = r.pushRecords.PutReviewPR(key, store.ReviewPR{ReadyAt: time.Time{}, UpdatedAt: end})
	if err != nil {
		return fmt.Errorf("keep %s time: %w", stage, err)
	}

	return nil
}

// measureHeadTime records one stage of a head commit once, from pushed to end.
func (r *Recorder) measureHeadTime(
	ctx context.Context, repository, sha, stage string, pushed, end time.Time,
) error {
	if end.Before(pushed) {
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

	seconds := end.Sub(pushed).Seconds()
	r.headPush.Record(ctx, seconds, metric.WithAttributes(
		attribute.String("repository", repository), attribute.String("stage", stage),
	))
	r.log.InfoContext(ctx, "head timing", "repository", repository,
		"head_sha", cleanText(sha, logTextLimit), "stage", stage, "seconds", seconds)

	return nil
}

// recordMerge counts one merge and records its trace, with the merge commit
// hash the law-effect report reads. It runs once per merge, after the claim.
func (r *Recorder) recordMerge(ctx context.Context, repo attribute.KeyValue, closed ClosedPR) {
	r.merges.Add(ctx, 0, metric.WithAttributes(repo))
	r.merges.Add(ctx, 1, metric.WithAttributes(repo))

	_, span := r.tracer.Start(ctx, "github.pull_request.merge",
		trace.WithTimestamp(closed.MergedAt),
		trace.WithAttributes(repo,
			attribute.String("github.pull_request.merge_commit", closed.MergeCommitSHA)))
	span.End(trace.WithTimestamp(closed.MergedAt))
}
