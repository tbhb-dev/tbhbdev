// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"
	"fmt"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
)

// issue holds the timestamps and identity used for issue metrics.
//
//nolint:tagliatelle // GitHub uses these field names.
type issue struct {
	PullRequest *struct{} `json:"pull_request"`
	NodeID      string    `json:"node_id"`
	CreatedAt   string    `json:"created_at"`
	ClosedAt    string    `json:"closed_at"`
}

func (r *Recorder) recordIssue(ctx context.Context, repository, event, action string, payload issue) error {
	created := parseTime(payload.CreatedAt)
	if payload.PullRequest == nil && (r.issueEpoch.IsZero() || !created.After(r.issueEpoch)) {
		return nil
	}

	closed := parseTime(payload.ClosedAt)
	if event == "issues" && action == actionClosed && !closed.Before(created) && payload.NodeID != "" {
		// A later close after a reopen is still an event, but the first close ends cycle time.
		claimed, err := r.claim(ctx, payload.NodeID+"\x00issue_ended")
		if err != nil {
			return fmt.Errorf("claim issue cycle time: %w", err)
		}

		if claimed {
			r.issueCycle.Record(ctx, closed.Sub(created).Seconds(),
				metric.WithAttributes(attribute.String("repository", repository)))
		}
	}

	r.recordEvent(ctx, repository, event, action)

	return nil
}
