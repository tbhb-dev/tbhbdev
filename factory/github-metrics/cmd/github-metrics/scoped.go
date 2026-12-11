// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"encoding/json"

	"go.tbhb.dev/tbhbdev/factory/support/repofilter"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/worker"
)

// scopedRecorder drops queued deliveries from repositories outside the
// configured scope, so entries queued before a narrower allowlist took effect
// don't export metrics. A dropped entry counts as consumed, and the worker
// removes it. A delivery with no repository passes, as at the receiver.
type scopedRecorder struct {
	next  worker.Recorder
	scope repofilter.Filter
}

func (s scopedRecorder) Record(ctx context.Context, event string, body []byte) error {
	var delivery struct {
		Repository struct {
			FullName string `json:"full_name"` //nolint:tagliatelle // GitHub uses this field name.
		} `json:"repository"`
	}

	err := json.Unmarshal(body, &delivery)
	if err == nil && delivery.Repository.FullName != "" && !s.scope.Allows(delivery.Repository.FullName) {
		return nil
	}

	return s.next.Record(ctx, event, body)
}
