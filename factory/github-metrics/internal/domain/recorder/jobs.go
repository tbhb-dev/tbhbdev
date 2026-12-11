// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
)

func (r *Recorder) recordJob(
	ctx context.Context,
	repository, defaultBranch string,
	body json.RawMessage,
) error {
	var job workflowJob

	err := json.Unmarshal(body, &job)
	// Forget the run after the claim attempt, including when the claim fails.
	defer r.forgetCheckRun(job.ID)

	if err != nil || job.ID == 0 {
		return nil
	}

	claimed, err := r.claim(ctx, strconv.FormatInt(job.ID, 10)+"\x00ci_job")
	if err != nil {
		return fmt.Errorf("claim ci job milestone: %w", err)
	}

	if !claimed {
		return nil
	}

	r.recordJobTiming(ctx, repository, defaultBranch, job)

	if job.Conclusion == failure {
		r.recordFailedJob(ctx, repository, job)
	}

	r.recordEvent(ctx, repository, "workflow_job", actionCompleted)

	return nil
}

func (r *Recorder) recordJobTiming(
	ctx context.Context,
	repository, defaultBranch string,
	job workflowJob,
) {
	eventClass, runner := jobEventClass(job.HeadBranch, defaultBranch), "none"
	if len(job.Labels) > 0 {
		runner = job.Labels[0]
	}

	values := []struct{ key, value string }{
		{"repository", repository},
		{"workflow", job.WorkflowName},
		{"job", job.Name},
		{"conclusion", job.Conclusion},
		{"event_class", eventClass},
		{"runner", runner},
	}
	attrs := make([]attribute.KeyValue, 0, len(values))
	fields := []any{}

	for _, field := range values {
		// The scrape job label overwrites a job attribute, so the metric uses ci_job. Logs keep job.
		attrKey := field.key
		if attrKey == "job" {
			attrKey = "ci_job"
		}

		attrs = append(attrs, attribute.String(attrKey, cleanText(field.value, metricNameLimit)))
		fields = append(fields, field.key, cleanText(field.value, logTextLimit))
	}

	fields = append(fields,
		"head_branch", cleanText(job.HeadBranch, logTextLimit),
		"head_sha", cleanText(job.HeadSHA, logTextLimit), "run_id", job.RunID, "job_id", job.ID)

	for _, duration := range []struct {
		histogram        metric.Float64Histogram
		name, start, end string
	}{
		{r.ciJobQueue, "queue_seconds", job.CreatedAt, job.StartedAt},
		{r.ciJobRun, "run_seconds", job.StartedAt, job.CompletedAt},
	} {
		start, end := parseTime(duration.start), parseTime(duration.end)
		if start.IsZero() || end.IsZero() || end.Before(start) {
			continue
		}

		seconds := end.Sub(start).Seconds()
		duration.histogram.Record(ctx, seconds, metric.WithAttributes(attrs...))
		fields = append(fields, duration.name, seconds)
	}

	r.log.InfoContext(ctx, "ci job finished", fields...)
}

// jobEventClass approximates the trigger: scheduled and manual runs on the default
// branch count as push, and other triggers on non-default branches count as pull_request.
func jobEventClass(branch, defaultBranch string) string {
	switch {
	case strings.HasPrefix(branch, "gh-readonly-queue/"):
		return "merge_group"
	case branch == defaultBranch:
		return "push"
	default:
		return eventPullRequest
	}
}

func (r *Recorder) recordFailedJob(ctx context.Context, repository string, job workflowJob) {
	var failedSteps []string

	for _, step := range job.Steps {
		if step.Conclusion == failure {
			failedSteps = append(failedSteps, step.Name)
			if len(failedSteps) == failedStepsLimit {
				break
			}
		}
	}

	const repositoryKey, workflowKey, jobKey = "repository", "workflow", "job"

	repository = cleanText(repository, logTextLimit)
	r.log.InfoContext(ctx, "ci job failed",
		repositoryKey, repository,
		workflowKey, cleanText(job.WorkflowName, logTextLimit),
		jobKey, cleanText(job.Name, logTextLimit),
		"failed_steps", cleanText(strings.Join(failedSteps, ", "), logTextLimit),
		"head_branch", cleanText(job.HeadBranch, logTextLimit),
		"head_sha", cleanText(job.HeadSHA, logTextLimit),
		"run_id", job.RunID,
		"started_at", cleanText(job.StartedAt, logTextLimit),
		"completed_at", cleanText(job.CompletedAt, logTextLimit))

	r.ciJobFailures.Add(ctx, 1, metric.WithAttributes(
		attribute.String(repositoryKey, repository),
		attribute.String(workflowKey, cleanText(job.WorkflowName, metricNameLimit)),
		attribute.String("ci_job", cleanText(job.Name, metricNameLimit)),
	))
}
