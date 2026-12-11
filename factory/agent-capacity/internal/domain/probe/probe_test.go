// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package probe_test

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/domain/probe"
)

type fakeSource func(ctx context.Context, now time.Time) ([]capacity.Reading, error)

func (f fakeSource) Probe(ctx context.Context, now time.Time) ([]capacity.Reading, error) {
	return f(ctx, now)
}

type timerReq struct {
	ch chan time.Time
	d  time.Duration
}

type loopTest struct {
	registered chan timerReq
	now        *atomic.Int64
	cancel     context.CancelFunc
	done       chan struct{}
	failures   chan error
}

func readingAt(resetAt time.Time) capacity.Reading {
	var reading capacity.Reading

	reading.ResetAt = resetAt

	return reading
}

func startLoop(t *testing.T, start time.Time, interval time.Duration, source probe.Source) *loopTest {
	t.Helper()

	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)

	loop := &loopTest{
		registered: make(chan timerReq, 4),
		now:        new(atomic.Int64),
		cancel:     cancel,
		done:       make(chan struct{}),
		failures:   make(chan error, 8),
	}
	loop.now.Store(start.UnixNano())

	schedule := probe.Schedule{
		Source:   source,
		Now:      func() time.Time { return time.Unix(0, loop.now.Load()).UTC() },
		Interval: interval,
		Failed:   func(err error) { loop.failures <- err },
		NewTimer: func(d time.Duration) (<-chan time.Time, func()) {
			ch := make(chan time.Time, 1)
			loop.registered <- timerReq{ch: ch, d: d}

			return ch, func() {}
		},
	}

	go func() {
		defer close(loop.done)

		schedule.Run(ctx)
	}()

	return loop
}

// failAfterFirst reports a reading with the reset time once, then fails.
func failAfterFirst(resetAt time.Time) fakeSource {
	calls := 0

	return fakeSource(func(context.Context, time.Time) ([]capacity.Reading, error) {
		calls++
		if calls == 1 {
			return []capacity.Reading{readingAt(resetAt)}, nil
		}

		return nil, errors.ErrUnsupported
	})
}

func TestRunKeepsRunningAfterFailure(t *testing.T) {
	t.Parallel()

	calls := 0

	var loop *loopTest

	loop = startLoop(t, time.Unix(100000, 0).UTC(), time.Minute, fakeSource(
		func(context.Context, time.Time) ([]capacity.Reading, error) {
			calls++
			if calls == 1 {
				return nil, errors.ErrUnsupported
			}

			loop.cancel()

			return nil, nil
		},
	))

	req := <-loop.registered
	assert.Equal(t, time.Minute, req.d)

	req.ch <- time.Time{}

	<-loop.done
	assert.Equal(t, 2, calls)
	require.ErrorIs(t, <-loop.failures, errors.ErrUnsupported)
	assert.Empty(t, loop.failures)
}

func TestRunResetTimeStartsAtOnce(t *testing.T) {
	t.Parallel()

	startTime := time.Unix(100000, 0).UTC()
	resetAt := startTime.Add(5 * time.Minute)
	calls := 0

	var loop *loopTest

	loop = startLoop(t, startTime, 15*time.Minute, fakeSource(
		func(context.Context, time.Time) ([]capacity.Reading, error) {
			calls++
			if calls == 1 {
				return []capacity.Reading{readingAt(resetAt)}, nil
			}

			loop.cancel()

			return nil, nil
		},
	))

	intervalReq := <-loop.registered
	resetReq := <-loop.registered

	assert.Equal(t, 15*time.Minute, intervalReq.d)
	assert.Equal(t, 5*time.Minute, resetReq.d)

	loop.now.Store(resetAt.UnixNano())

	resetReq.ch <- resetAt

	<-loop.done
	assert.Equal(t, 2, calls)
}

func TestRunRetriesAtOnceWhenFailureCrossedReset(t *testing.T) {
	t.Parallel()

	resetAt := time.Date(2026, 11, 15, 7, 19, 38, 0, time.UTC)
	calls := 0

	var loop *loopTest

	loop = startLoop(t, resetAt.Add(-10*time.Minute), 5*time.Minute, fakeSource(
		func(context.Context, time.Time) ([]capacity.Reading, error) {
			calls++
			if calls == 1 {
				return []capacity.Reading{readingAt(resetAt)}, nil
			}

			if calls == 2 {
				loop.now.Store(resetAt.UnixNano())
			}

			return nil, context.DeadlineExceeded
		},
	))

	intervalReq := <-loop.registered

	assert.Equal(t, 5*time.Minute, intervalReq.d)
	assert.Equal(t, 10*time.Minute, (<-loop.registered).d)

	fireAt := resetAt.Add(-5 * time.Minute)
	loop.now.Store(fireAt.UnixNano())

	intervalReq.ch <- fireAt

	nextReq := <-loop.registered

	assert.Equal(t, 3, calls)
	assert.Equal(t, 5*time.Minute, nextReq.d)
	assert.Empty(t, loop.registered)

	loop.cancel()
	<-loop.done
}

func TestRunWaitsForEarliestFutureReset(t *testing.T) {
	t.Parallel()

	now := time.Unix(100000, 0).UTC()
	earlier := now.Add(5 * time.Minute)
	later := now.Add(10 * time.Minute)

	loop := startLoop(t, now, time.Hour, fakeSource(
		func(context.Context, time.Time) ([]capacity.Reading, error) {
			return []capacity.Reading{
				readingAt(now), readingAt(later), readingAt(earlier), readingAt(later.Add(time.Minute)),
			}, nil
		},
	))

	assert.Equal(t, time.Hour, (<-loop.registered).d)
	assert.Equal(t, 5*time.Minute, (<-loop.registered).d)

	loop.cancel()
	<-loop.done
}

func TestRunFailureBeforeResetKeepsReset(t *testing.T) {
	t.Parallel()

	now := time.Unix(100000, 0).UTC()
	resetAt := now.Add(10 * time.Minute)
	loop := startLoop(t, now, 5*time.Minute, failAfterFirst(resetAt))

	intervalReq := <-loop.registered

	assert.Equal(t, 10*time.Minute, (<-loop.registered).d)

	fireAt := now.Add(5 * time.Minute)
	loop.now.Store(fireAt.UnixNano())

	intervalReq.ch <- fireAt

	assert.Equal(t, 5*time.Minute, (<-loop.registered).d)
	assert.Equal(t, 5*time.Minute, (<-loop.registered).d)

	loop.cancel()
	<-loop.done
}

func TestRunFailureAfterResetWaitsForInterval(t *testing.T) {
	t.Parallel()

	now := time.Unix(100000, 0).UTC()
	resetAt := now.Add(2 * time.Minute)
	loop := startLoop(t, now, 5*time.Minute, failAfterFirst(resetAt))

	intervalReq := <-loop.registered

	assert.Equal(t, 2*time.Minute, (<-loop.registered).d)

	fireAt := now.Add(5 * time.Minute)
	loop.now.Store(fireAt.UnixNano())

	intervalReq.ch <- fireAt

	assert.Equal(t, 5*time.Minute, (<-loop.registered).d)
	assert.Empty(t, loop.registered)

	loop.cancel()
	<-loop.done
}
