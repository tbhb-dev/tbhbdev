// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package probe

import (
	"context"
	"testing"
	"testing/synctest"
	"time"

	"github.com/stretchr/testify/assert"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
)

func TestProbeResetTimeStartsAtOnce(t *testing.T) {
	t.Parallel()

	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()

		start := time.Now()
		resetAt := start.Add(5 * time.Minute)

		var observed []time.Time

		source := func(_ context.Context, now time.Time) ([]capacity.Reading, error) {
			observed = append(observed, now)
			if len(observed) == 2 {
				cancel()
			}

			return []capacity.Reading{readingAt(resetAt)}, nil
		}

		Probe{Source: source, Timeout: time.Minute}.Repeat(ctx, 15*time.Minute, func(error) {})
		assert.Equal(t, []time.Time{start, resetAt}, observed)
	})
}

func TestProbeResetDeadlineCrossedOnTimeout(t *testing.T) {
	t.Parallel()

	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()

		start := time.Now()
		interval := 5 * time.Minute
		resetAt := start.Add(2 * interval)

		var observed []time.Time

		source := func(ctx context.Context, now time.Time) ([]capacity.Reading, error) {
			observed = append(observed, now)

			switch len(observed) {
			case 1:
				return []capacity.Reading{readingAt(resetAt)}, nil
			case 2:
				<-ctx.Done()

				return nil, ctx.Err()
			default:
				cancel()

				return nil, nil
			}
		}

		var failures []error

		Probe{Source: source, Timeout: interval}.Repeat(ctx, interval, func(err error) {
			failures = append(failures, err)
		})
		assert.Equal(t, []time.Time{start, start.Add(interval), resetAt}, observed)
		assert.Equal(t, []error{context.DeadlineExceeded}, failures)
		assert.False(t, crossedReset(resetAt, resetAt, resetAt))
		assert.False(t, crossedReset(resetAt, start, start))
	})
}

func TestEarliestReset(t *testing.T) {
	t.Parallel()

	now := time.Unix(100000, 0).UTC()
	earlier := now.Add(5 * time.Minute)
	later := now.Add(10 * time.Minute)

	got, found := earliestReset([]capacity.Reading{
		readingAt(now),
		readingAt(later),
		readingAt(earlier),
		readingAt(later.Add(time.Minute)),
	}, now)
	assert.True(t, found)
	assert.Equal(t, earlier, got)

	_, found = earliestReset([]capacity.Reading{readingAt(now)}, now)
	assert.False(t, found)
}

func readingAt(resetAt time.Time) capacity.Reading {
	var reading capacity.Reading

	reading.ResetAt = resetAt

	return reading
}
