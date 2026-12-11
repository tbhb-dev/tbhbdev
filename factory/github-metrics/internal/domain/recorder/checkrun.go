// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
)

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
