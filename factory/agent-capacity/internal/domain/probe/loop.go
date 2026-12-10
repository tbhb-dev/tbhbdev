// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package probe holds the policy for when to probe a vendor for its capacity.
// A probe reads a source on an interval and again when a window resets.
// Adapters supply the source and the clock.
package probe

import (
	"context"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
)

// Source takes one probe reading of a vendor at the given time.
type Source interface {
	Read(ctx context.Context, now time.Time) ([]capacity.Reading, error)
}

// Clock supplies the time and timers. NewTimer returns the channel that fires after the duration
// and a function that stops the timer.
type Clock interface {
	Now() time.Time
	NewTimer(duration time.Duration) (<-chan time.Time, func())
}

// Loop probes a source every interval, and again as soon as a window it saw resets.
type Loop struct {
	Source   Source
	Clock    Clock
	Failed   func(ctx context.Context, err error)
	Interval time.Duration
}

// Run probes until the context ends. A failed probe goes to Failed and does not stop the loop.
// A failure whose deadline passed a reset is retried at once, because the reset made the reading stale.
func (l Loop) Run(ctx context.Context) {
	var nextReset time.Time

	for {
		started := l.Clock.Now()
		readings, err := l.Source.Read(ctx, started)
		current := l.Clock.Now()

		if err != nil {
			l.Failed(ctx, err)
		} else if reset, ok := earliestReset(readings, current); ok {
			nextReset = reset
		}

		if ctx.Err() != nil {
			return
		}

		if err != nil && crossedReset(nextReset, started, current) {
			nextReset = time.Time{}

			continue
		}

		if !nextReset.After(current) {
			nextReset = time.Time{}
		}

		intervalCh, stopInterval := l.Clock.NewTimer(l.Interval)

		var resetCh <-chan time.Time

		stopReset := func() {}
		if !nextReset.IsZero() {
			resetCh, stopReset = l.Clock.NewTimer(nextReset.Sub(current))
		}

		select {
		case <-ctx.Done():
			stopInterval()
			stopReset()

			return
		case <-intervalCh:
			stopReset()
		case <-resetCh:
			stopInterval()
		}
	}
}

func earliestReset(readings []capacity.Reading, now time.Time) (time.Time, bool) {
	var earliest time.Time

	for _, reading := range readings {
		if !reading.ResetAt.After(now) {
			continue
		}

		if earliest.IsZero() || reading.ResetAt.Before(earliest) {
			earliest = reading.ResetAt
		}
	}

	return earliest, !earliest.IsZero()
}

func crossedReset(nextReset, started, current time.Time) bool {
	return !nextReset.IsZero() && started.Before(nextReset) && !nextReset.After(current)
}
