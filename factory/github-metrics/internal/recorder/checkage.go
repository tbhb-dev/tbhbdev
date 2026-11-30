// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"
	"encoding/json"
	"fmt"
	"sync"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
)

// checkRunMaxAge is how long a check run may stay in progress before the
// recorder forgets it, so a missed completed event can't keep a run forever.
const checkRunMaxAge = 14 * 24 * time.Hour

const statusInProgress = "in_progress"

//nolint:tagliatelle // GitHub uses these field names.
type checkRun struct {
	Name        string `json:"name"`
	Conclusion  string `json:"conclusion"`
	Status      string `json:"status"`
	StartedAt   string `json:"started_at"`
	HeadSHA     string `json:"head_sha"`
	CompletedAt string `json:"completed_at"`
	CheckSuite  struct {
		HeadBranch string `json:"head_branch"`
	} `json:"check_suite"`
	ID int64 `json:"id"`
}

// runKey names the series of one check: its repository and check name.
type runKey struct{ repository, name string }

// runStart is when one in-progress check run began, with the series it feeds.
type runStart struct {
	started time.Time
	key     runKey
}

// checkAges holds the in-progress check runs by ID. A restart clears it, and
// a run that was in progress then appears again at its next event.
type checkAges struct {
	runs map[int64]runStart
	mu   sync.Mutex
}

func (r *Recorder) setupCheckAges(meter metric.Meter) error {
	r.checks.runs = map[int64]runStart{}

	_, err := meter.Float64ObservableGauge(
		"github.check.in_progress_seconds",
		metric.WithUnit("s"),
		metric.WithFloat64Callback(r.observeCheckAges),
	)
	if err != nil {
		return fmt.Errorf("create github.check.in_progress_seconds gauge: %w", err)
	}

	return nil
}

// trackCheckRun keeps a run while it is in progress and forgets it otherwise.
func (r *Recorder) trackCheckRun(repository string, run checkRun) {
	r.checks.mu.Lock()
	defer r.checks.mu.Unlock()

	started := parseTime(run.StartedAt)
	if run.Status != statusInProgress || started.IsZero() {
		delete(r.checks.runs, run.ID)

		return
	}

	r.checks.runs[run.ID] = runStart{
		started: started,
		key:     runKey{repository, cleanText(run.Name, metricNameLimit)},
	}
}

func (r *Recorder) trackJob(repository, action string, body json.RawMessage) {
	var job workflowJob

	err := json.Unmarshal(body, &job)
	if action != statusInProgress {
		r.forgetCheckRun(job.ID)

		return
	}

	started := parseTime(job.StartedAt)
	if err != nil || job.ID == 0 || started.IsZero() {
		return
	}

	r.checks.mu.Lock()
	defer r.checks.mu.Unlock()

	// Actions jobs and check runs share an ID.
	r.checks.runs[job.ID] = runStart{
		started: started,
		key:     runKey{repository, cleanText(job.Name, metricNameLimit)},
	}
}

func (r *Recorder) forgetCheckRun(runID int64) {
	if runID == 0 {
		return
	}

	r.checks.mu.Lock()
	defer r.checks.mu.Unlock()

	delete(r.checks.runs, runID)
}

// observeCheckAges reports the oldest age for each repository and check name.
func (r *Recorder) observeCheckAges(_ context.Context, observer metric.Float64Observer) error {
	r.checks.mu.Lock()
	defer r.checks.mu.Unlock()

	now, oldest := r.now(), map[runKey]float64{}

	for id, run := range r.checks.runs {
		age := now.Sub(run.started)
		if age > checkRunMaxAge {
			delete(r.checks.runs, id)

			continue
		}

		oldest[run.key] = max(oldest[run.key], age.Seconds())
	}

	for key, seconds := range oldest {
		observer.Observe(seconds, metric.WithAttributes(
			attribute.String("repository", key.repository),
			attribute.String("name", key.name),
		))
	}

	return nil
}

func (r *Recorder) recordCheckRun(
	ctx context.Context, repo attribute.KeyValue, action, defaultBranch string, run checkRun,
) {
	const conclusion = "conclusion"

	for _, known := range []string{
		"success", failure, "cancelled", "skipped", "neutral",
		"timed_out", "action_required", "stale", "startup_failure",
	} {
		r.conclusions.Add(ctx, 0, metric.WithAttributes(repo,
			attribute.String(conclusion, known)))
	}

	if action != actionCompleted {
		return
	}

	r.conclusions.Add(ctx, 1, metric.WithAttributes(repo,
		attribute.String(conclusion, run.Conclusion)))

	if run.Name != conclusion || run.Conclusion == "" ||
		defaultBranch == "" || run.CheckSuite.HeadBranch != defaultBranch {
		return
	}

	var red int64
	if run.Conclusion == failure || run.Conclusion == "timed_out" {
		red = 1
	}

	r.mainRed.Record(ctx, red, metric.WithAttributes(repo))
}
