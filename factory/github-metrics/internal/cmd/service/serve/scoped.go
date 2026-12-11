// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package serve

import (
	"context"
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/support/repofilter"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/receiver"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/worker"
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
	name := receiver.RepositoryName(body)
	if name != "" && !s.scope.Allows(name) {
		return nil
	}

	err := s.next.Record(ctx, event, body)
	if err != nil {
		return fmt.Errorf("record scoped delivery: %w", err)
	}

	return nil
}
