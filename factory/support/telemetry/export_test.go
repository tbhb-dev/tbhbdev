// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry

import (
	"context"
	"testing"
	"testing/synctest"
	"time"
)

func TestFlushSharesDeadline(t *testing.T) {
	t.Parallel()

	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		cancel()

		release := make(chan struct{})
		defer close(release)

		start := time.Now()
		limit := start.Add(100 * time.Millisecond)
		shutdown := func(ctx context.Context) error {
			if deadline, ok := ctx.Deadline(); !ok || !deadline.Equal(limit) || !time.Now().Equal(start) {
				t.Errorf("shutdown started at %v with deadline %v, want %v and %v", time.Now(), deadline, start, limit)
			}

			<-release

			return nil
		}

		flush(ctx, shutdown, shutdown)

		if elapsed := time.Since(start); elapsed != 100*time.Millisecond {
			t.Errorf("flush took %v, want 100 ms", elapsed)
		}
	})
}
