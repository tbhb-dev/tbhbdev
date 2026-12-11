// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"
	"fmt"
	"regexp"
	"strings"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
)

// milestone applies the eligibility rule to one milestone time, claims it, and
// calls record only after a true claim.
func (r *Recorder) milestone(
	ctx context.Context,
	closed ClosedPR,
	name string,
	when time.Time,
	record func(),
) (Result, error) {
	skip, err := r.checkEligibility(when, closed.Repair)
	if err != nil {
		return "", err
	}

	if skip == ResultPreFloor && name == milestoneMerged {
		return ResultPreFloor, nil
	}

	claimed, err := r.claim(ctx, closed.NodeID+"\x00"+name)
	if err != nil {
		return "", fmt.Errorf("claim %s milestone: %w", name, err)
	}

	switch {
	case skip != "":
		return skip, nil
	case !claimed:
		return ResultAlreadyCounted, nil
	}

	record()

	return ResultRecorded, nil
}

func (r *Recorder) recordCycleTime(ctx context.Context, repo attribute.KeyValue, closed ClosedPR) {
	start, source := cycleStart(closed.CreatedAt, closed.Body)
	if start.IsZero() || closed.EndedAt.Before(start) {
		return
	}

	r.cycleTime.Record(ctx, closed.EndedAt.Sub(start).Seconds(), metric.WithAttributes(repo,
		attribute.String("state", closed.EndedState), attribute.String("start_source", source)))
}

func cycleStart(start time.Time, body string) (time.Time, string) {
	// pr_created is interim: the owner's rule starts at the earliest commit time.
	// That needs the REST commits call in a later change, so interim values read low.
	source := "pr_created"
	startedAt := regexp.MustCompile(`\bstarted_at[:=]\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)`)

	for line := range strings.Lines(body) {
		if !strings.HasPrefix(line, "Generated-by:") && !strings.HasPrefix(line, "Assisted-by:") {
			continue
		}

		for _, match := range startedAt.FindAllStringSubmatch(line, -1) {
			candidate, parseErr := time.Parse("2006-01-02T15:04:05Z", match[1])
			if parseErr == nil && candidate.Before(start) {
				start, source = candidate, "started_at"
			}
		}
	}

	return start, source
}
