// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package recorder records metrics and logs from queued GitHub deliveries.
package recorder

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
	"go.opentelemetry.io/otel/trace"
	"go.opentelemetry.io/otel/trace/noop"
)

// maxAge is how old a milestone may be and still count, as appendix A step 5 says.
const maxAge = 24 * time.Hour

const (
	eventPullRequest = "pull_request"
	eventIssues      = "issues"
	actionClosed     = "closed"
	actionCompleted  = "completed"
	failure          = "failure"
	milestoneMerged  = "merged"
	milestoneEnded   = "ended"
	logTextLimit     = 128
	metricNameLimit  = 64
	failedStepsLimit = 8
)

// ErrNoLedger means New got no milestone ledger or push records.
var ErrNoLedger = errors.New("recorder needs a ledger")

// Ledger holds what the eligibility rule reads and the one claim per milestone.
// The store satisfies it.
type Ledger interface {
	// Created returns the time of the store's first open.
	Created() time.Time
	// RepairFloor returns the time of the claiming recorder's first start.
	RepairFloor() (time.Time, error)
	// ClaimMilestone returns true and keeps the key when it was absent.
	ClaimMilestone(key string) (bool, error)
	// ClaimMilestoneFor also returns true when the same owner holds the key.
	ClaimMilestoneFor(key string, owner uint64) (bool, error)
}

// Result says what RecordClosed did with one milestone.
type Result string

// The results of one milestone.
const (
	ResultTooOld         Result = "too_old"
	ResultPreFloor       Result = "pre_floor"
	ResultAlreadyCounted Result = "already_counted"
	ResultRecorded       Result = "recorded"
)

// Outcome holds the result for each milestone of a closed PR. A milestone the
// PR doesn't have, or has no valid time for, keeps an empty result.
type Outcome struct{ Merged, Ended Result }

// ClosedPR is a closed pull request from a webhook body or a REST list item.
// The first end's time and state travel together, apart from the merge.
type ClosedPR struct {
	CreatedAt, MergedAt, EndedAt time.Time
	// MergeCommitSHA is the commit the merge made on the base branch.
	Repository, NodeID, Body, MergeCommitSHA string
	// EndedState is "merged" or "closed" and picks the cycle time series.
	EndedState string
	Merged     bool
	Repair     bool
}

// Recorder records metrics and logs for GitHub events.
type Recorder struct {
	events, merges, conclusions, dropped metric.Int64Counter
	ciJobFailures                        metric.Int64Counter
	cycleTime, ciJobQueue, ciJobRun      metric.Float64Histogram
	issueCycleTime                       metric.Float64Histogram
	issueEpoch                           time.Time
	mainRed                              metric.Int64Gauge
	review                               reviewInstruments
	headPush                             metric.Float64Histogram
	ledger                               Ledger
	pushRecords                          PushRecords
	log                                  *slog.Logger
	now                                  func() time.Time
	tracer                               trace.Tracer
	checks                               checkAges
	planEvents                           bool
}

type workflowJob struct {
	CreatedAt    string   `json:"created_at"` //nolint:tagliatelle // GitHub uses this field name.
	Labels       []string `json:"labels"`
	WorkflowName string   `json:"workflow_name"` //nolint:tagliatelle // GitHub uses this field name.
	Name         string   `json:"name"`
	Conclusion   string   `json:"conclusion"`
	HeadBranch   string   `json:"head_branch"`  //nolint:tagliatelle // GitHub uses this field name.
	HeadSHA      string   `json:"head_sha"`     //nolint:tagliatelle // GitHub uses this field name.
	StartedAt    string   `json:"started_at"`   //nolint:tagliatelle // GitHub uses this field name.
	CompletedAt  string   `json:"completed_at"` //nolint:tagliatelle // GitHub uses this field name.
	Steps        []struct {
		Name       string `json:"name"`
		Conclusion string `json:"conclusion"`
	} `json:"steps"`
	ID    int64 `json:"id"`
	RunID int64 `json:"run_id"` //nolint:tagliatelle // GitHub uses this field name.
}

// WorkflowJob is the shared GitHub job payload.
type WorkflowJob = workflowJob

// JobEventClass uses the live recorder's branch classification.
func JobEventClass(
	branch, defaultBranch string,
) string {
	return jobEventClass(branch, defaultBranch)
}

// Option changes how New builds a Recorder.
type Option func(*Recorder)

// WithIssueEpoch makes the recorder skip every issue created before the epoch,
// so bulk-imported history stays out of the issue metrics. A zero epoch counts all issues.
func WithIssueEpoch(epoch time.Time) Option {
	return func(r *Recorder) { r.issueEpoch = epoch }
}

// WithPlanEvents enables recording for Plan deliveries.
func WithPlanEvents(enabled bool) Option {
	return func(r *Recorder) { r.planEvents = enabled }
}

// New creates the instruments used to record deliveries. The ledger claims
// each milestone before it counts. Push records keep times for head stages.
func New(
	meter metric.Meter, ledger Ledger, records PushRecords, log *slog.Logger, options ...Option,
) (*Recorder, error) {
	if ledger == nil || records == nil {
		return nil, ErrNoLedger
	}

	var recorder Recorder

	recorder.ledger, recorder.pushRecords, recorder.log, recorder.now = ledger, records, log, time.Now
	recorder.tracer = noop.NewTracerProvider().Tracer("github-metrics")

	for _, option := range options {
		option(&recorder)
	}

	for _, counter := range []struct {
		target *metric.Int64Counter
		name   string
	}{
		{&recorder.events, "github.events"},
		{&recorder.merges, "github.pr.merges"},
		{&recorder.conclusions, "github.check.conclusions"},
		{&recorder.dropped, "github.events.dropped"},
		{&recorder.ciJobFailures, "ci_job_failures_total"},
	} {
		instrument, err := meter.Int64Counter(counter.name)
		if err != nil {
			return nil, fmt.Errorf("create %s counter: %w", counter.name, err)
		}

		*counter.target = instrument
	}

	for _, reason := range []string{"empty_event", "bad_body", "no_node_id"} {
		recorder.dropped.Add(context.Background(), 0,
			metric.WithAttributes(attribute.String("reason", reason)))
	}

	err := recorder.setupDurations(meter)
	if err != nil {
		return nil, err
	}

	err = recorder.setupReviewInstruments(meter)
	if err != nil {
		return nil, err
	}

	err = recorder.setupCheckAges(meter)
	if err != nil {
		return nil, err
	}

	recorder.mainRed, err = meter.Int64Gauge("github.main.red")
	if err != nil {
		return nil, fmt.Errorf("create github.main.red gauge: %w", err)
	}

	return &recorder, nil
}

// Record counts a delivery or a drop before allowing its removal from the queue.
func (r *Recorder) Record(ctx context.Context, event string, body []byte) error {
	if event == "" {
		r.dropped.Add(ctx, 1, metric.WithAttributes(attribute.String("reason", "empty_event")))

		return nil
	}

	delivery, accepted := r.readDelivery(ctx, body)
	if !accepted {
		return nil
	}

	repository := delivery.Repository.FullName
	if repository == "" {
		repository = "unknown"
	}

	// Claim before any Add, so a claim error leaves the retried entry uncounted.
	if tracksPullRequest(event, delivery.Action) {
		if delivery.PullRequest.NodeID == "" {
			r.dropped.Add(ctx, 1, metric.WithAttributes(attribute.String("reason", "no_node_id")))

			return nil
		}

		err := r.recordPullRequest(ctx, repository, delivery.Action, delivery.PullRequest)
		if err != nil {
			return err
		}
	}

	err := r.recordIssueClosed(ctx, repository, event, delivery)
	if err != nil {
		return err
	}

	err = r.recordHeadTiming(ctx, repository, event, delivery.headEvent)
	if err != nil {
		return err
	}

	if event == "workflow_job" {
		if delivery.Action != actionCompleted {
			r.trackJob(repository, delivery.Action, delivery.WorkflowJob)
		} else {
			return r.recordJob(ctx, repository, delivery.Repository.DefaultBranch, delivery.WorkflowJob)
		}
	}

	r.recordEvent(ctx, repository, event, delivery.Action)

	if event == "check_run" {
		r.trackCheckRun(repository, delivery.CheckRun)
		r.recordCheckRun(ctx, attribute.String("repository", repository), delivery.Action,
			delivery.Repository.DefaultBranch, delivery.CheckRun)
	}

	return nil
}

func tracksPullRequest(event, action string) bool {
	return event == eventPullRequest && (action == actionClosed || action == "reopened")
}

// RecordClosed counts the merge and the first end of a closed PR once each.
// A milestone at least 24 hours old or at or before the store's creation time
// is claimed without recording and returns ResultTooOld.
// For a repair, an otherwise eligible milestone at or before the repair floor
// returns ResultPreFloor without recording. The repair claims ended to guard
// against a second cycle time after a reopen, and leaves merged unclaimed so
// a queued webhook can still count the merge. Webhook closes ignore the floor.
// A floor read or claim error returns before recording the milestone, so the
// caller can retry.
func (r *Recorder) RecordClosed(ctx context.Context, closed ClosedPR) (Outcome, error) {
	var (
		out Outcome
		err error
	)

	repo := attribute.String("repository", closed.Repository)

	if closed.Merged && !closed.MergedAt.IsZero() {
		out.Merged, err = r.milestone(ctx, closed, milestoneMerged, closed.MergedAt,
			func() { r.recordMerge(ctx, repo, closed) })
		if err != nil {
			return out, err
		}
	}

	if !closed.EndedAt.IsZero() && !closed.CreatedAt.IsZero() {
		out.Ended, err = r.milestone(ctx, closed, milestoneEnded, closed.EndedAt,
			func() { r.recordCycleTime(ctx, repo, closed) })
	}

	return out, err
}

func (r *Recorder) readDelivery(ctx context.Context, body []byte) (deliveryBody, bool) {
	var delivery deliveryBody

	err := json.Unmarshal(body, &delivery)
	if err != nil {
		r.dropped.Add(ctx, 1, metric.WithAttributes(attribute.String("reason", "bad_body")))

		return delivery, false
	}

	return delivery, r.planEvents || delivery.Issue.Type.Name != "Plan"
}

//nolint:mnd // The histograms have fixed duration buckets in seconds.
func (r *Recorder) setupDurations(meter metric.Meter) error {
	for _, histogram := range []struct {
		target *metric.Float64Histogram
		name   string
	}{
		{&r.cycleTime, "github.pr.cycle_time"},
		{&r.issueCycleTime, "github.issue.cycle_time"},
		{&r.headPush, "github.pr.head.push_seconds"},
	} {
		instrument, err := meter.Float64Histogram(histogram.name, metric.WithUnit("s"),
			metric.WithExplicitBucketBoundaries(longDurationBuckets()...))
		if err != nil {
			return fmt.Errorf("create %s histogram: %w", histogram.name, err)
		}

		*histogram.target = instrument
	}

	for _, histogram := range []struct {
		target *metric.Float64Histogram
		name   string
	}{
		{&r.ciJobQueue, "github.ci.job.queue_seconds"},
		{&r.ciJobRun, "github.ci.job.run_seconds"},
	} {
		instrument, histErr := meter.Float64Histogram(
			histogram.name,
			metric.WithUnit("s"),
			metric.WithExplicitBucketBoundaries(
				5,
				15,
				30,
				60,
				120,
				300,
				600,
				900,
				1200,
				1800,
				2700,
				3600,
				5400,
				7200,
			),
		)
		if histErr != nil {
			return fmt.Errorf("create %s histogram: %w", histogram.name, histErr)
		}

		*histogram.target = instrument
	}

	return nil
}

func (r *Recorder) recordEvent(ctx context.Context, repository, event, action string) {
	repo := attribute.String("repository", repository)
	r.merges.Add(ctx, 0, metric.WithAttributes(repo))

	eventAttrs := metric.WithAttributes(repo,
		attribute.String("event", event), attribute.String("action", action))
	r.events.Add(ctx, 0, eventAttrs)
	r.events.Add(ctx, 1, eventAttrs)
}

// recordPullRequest handles closes and reopens. Reopening a PR created at or before
// the repair floor claims ended in case the old recorder counted the first close.
func (r *Recorder) recordPullRequest(
	ctx context.Context,
	repository, action string,
	request pullRequest,
) error {
	if action == actionClosed {
		_, err := r.RecordClosed(ctx, closedFromWebhook(repository, request))

		return err
	}

	floor, err := r.ledger.RepairFloor()
	if err != nil {
		return fmt.Errorf("read repair floor: %w", err)
	}

	if !parseTime(request.CreatedAt).After(floor) {
		_, err = r.ledger.ClaimMilestone(request.NodeID + "\x00" + milestoneEnded)
		if err != nil {
			return fmt.Errorf("claim ended milestone: %w", err)
		}
	}

	return nil
}

func cleanText(text string, limit int) string {
	text = strings.ReplaceAll(strings.ReplaceAll(text, "\n", ""), "\r", "")
	for i := range text {
		if limit == 0 {
			return text[:i]
		}

		limit--
	}

	return text
}

func parseTime(text string) time.Time {
	parsed, err := time.Parse(time.RFC3339, text)
	if err != nil {
		return time.Time{}
	}

	return parsed
}
