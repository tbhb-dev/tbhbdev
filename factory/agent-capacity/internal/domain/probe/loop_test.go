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

const interval = 15 * time.Minute

type timerRequest struct {
	fire     chan time.Time
	duration time.Duration
}

// fakeClock is the clock port of a test. It reads the stored time and hands each timer request to the test.
type fakeClock struct {
	timers  chan timerRequest
	now     atomic.Int64
	stopped atomic.Int32
}

func newFakeClock(start time.Time) *fakeClock {
	clock := &fakeClock{timers: make(chan timerRequest, 4), now: atomic.Int64{}, stopped: atomic.Int32{}}
	clock.set(start)

	return clock
}

func (c *fakeClock) Now() time.Time { return time.Unix(0, c.now.Load()).UTC() }

func (c *fakeClock) NewTimer(duration time.Duration) (<-chan time.Time, func()) {
	fire := make(chan time.Time, 1)
	c.timers <- timerRequest{fire: fire, duration: duration}

	return fire, func() { c.stopped.Add(1) }
}

func (c *fakeClock) set(at time.Time) { c.now.Store(at.UnixNano()) }

// fakeSource is the source port of a test. Each call runs the next step, and the last step repeats.
type fakeSource struct {
	steps []func() ([]capacity.Reading, error)
	calls int
}

func (s *fakeSource) Read(_ context.Context, _ time.Time) ([]capacity.Reading, error) {
	step := s.steps[min(s.calls, len(s.steps)-1)]
	s.calls++

	return step()
}

func resetting(at ...time.Time) func() ([]capacity.Reading, error) {
	return func() ([]capacity.Reading, error) {
		readings := make([]capacity.Reading, 0, len(at))

		for _, resetAt := range at {
			var reading capacity.Reading

			reading.ResetAt = resetAt
			readings = append(readings, reading)
		}

		return readings, nil
	}
}

func failing() ([]capacity.Reading, error) {
	return nil, errors.ErrUnsupported
}

func start(
	t *testing.T, source probe.Source, clock probe.Clock, failures *[]error,
) (context.CancelFunc, <-chan struct{}) {
	t.Helper()

	ctx, cancel := context.WithCancel(t.Context())
	t.Cleanup(cancel)

	loop := probe.Loop{
		Interval: interval,
		Source:   source,
		Clock:    clock,
		Failed:   func(_ context.Context, err error) { *failures = append(*failures, err) },
	}
	done := make(chan struct{})

	go func() {
		defer close(done)

		loop.Run(ctx)
	}()

	return cancel, done
}

func TestLoopWakesAtTheEarliestFutureReset(t *testing.T) {
	t.Parallel()

	begin := time.Unix(100000, 0).UTC()
	clock := newFakeClock(begin)
	source := &fakeSource{steps: []func() ([]capacity.Reading, error){
		resetting(begin, begin.Add(10*time.Minute), begin.Add(5*time.Minute), begin.Add(20*time.Minute)),
		resetting(),
	}, calls: 0}

	var failures []error

	cancel, done := start(t, source, clock, &failures)

	assert.Equal(t, interval, (<-clock.timers).duration)

	reset := <-clock.timers
	assert.Equal(t, 5*time.Minute, reset.duration)

	clock.set(begin.Add(5 * time.Minute))

	reset.fire <- clock.Now()

	assert.Equal(t, interval, (<-clock.timers).duration)
	assert.Empty(t, failures)
	assert.Equal(t, 2, source.calls)
	assert.Equal(t, int32(1), clock.stopped.Load(), "the interval timer stops when the reset timer fires")

	cancel()
	<-done
}

func TestLoopReportsFailuresAndKeepsRunning(t *testing.T) {
	t.Parallel()

	begin := time.Unix(100000, 0).UTC()
	resetAt := begin.Add(10 * time.Minute)
	clock := newFakeClock(begin)

	var cancel context.CancelFunc

	source := &fakeSource{steps: []func() ([]capacity.Reading, error){
		failing,
		resetting(resetAt),
		failing,
		failing,
		func() ([]capacity.Reading, error) {
			cancel()

			return nil, nil
		},
	}, calls: 0}

	var failures []error

	cancel, done := start(t, source, clock, &failures)

	first := <-clock.timers

	first.fire <- clock.Now()

	second := <-clock.timers
	<-clock.timers

	second.fire <- clock.Now()

	<-clock.timers

	pending := <-clock.timers
	clock.set(resetAt)

	pending.fire <- clock.Now()

	third := <-clock.timers
	assert.Equal(t, interval, third.duration, "a failure after the reset leaves only the interval timer")

	third.fire <- clock.Now()

	<-done

	require.Len(t, failures, 3)
	require.ErrorIs(t, failures[0], errors.ErrUnsupported)
	assert.Equal(t, 5, source.calls)
}

func TestLoopRetriesAtOnceWhenAFailureCrossedTheReset(t *testing.T) {
	t.Parallel()

	begin := time.Unix(100000, 0).UTC()
	resetAt := begin.Add(10 * time.Minute)
	clock := newFakeClock(begin)
	source := &fakeSource{steps: []func() ([]capacity.Reading, error){
		resetting(resetAt),
		func() ([]capacity.Reading, error) {
			clock.set(resetAt)

			return nil, context.DeadlineExceeded
		},
		resetting(),
	}, calls: 0}

	var failures []error

	cancel, done := start(t, source, clock, &failures)

	intervalTimer := <-clock.timers
	<-clock.timers

	clock.set(begin.Add(5 * time.Minute))

	intervalTimer.fire <- clock.Now()

	assert.Equal(t, interval, (<-clock.timers).duration, "no timer waits between the failed call and the retry")
	assert.Equal(t, 3, source.calls)
	require.Len(t, failures, 1)

	cancel()
	<-done
}
