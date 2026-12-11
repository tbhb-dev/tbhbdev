// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package probe decides when a repeating usage probe runs again.
// It owns the scheduling policy only; sources and timers are ports the caller supplies.
package probe

import (
	"context"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
)

// Source takes one reading set from a vendor for the time given.
type Source interface {
	Probe(ctx context.Context, now time.Time) ([]capacity.Reading, error)
}

// Timer starts a timer and returns its channel and a stop function.
type Timer func(time.Duration) (<-chan time.Time, func())

// Schedule describes one probe loop. Failed receives each failed probe; the loop goes on.
type Schedule struct {
	Source   Source
	Now      func() time.Time
	NewTimer Timer
	Failed   func(error)
	Interval time.Duration
}

// Run probes, then waits for the interval or the earliest known reset, whichever comes first,
// until the context ends. A failed probe that crossed a known reset retries at once.
func (s Schedule) Run(ctx context.Context) {
	var nextReset time.Time

	for {
		started := s.Now()
		readings, err := s.Source.Probe(ctx, started)
		current := s.Now()

		if err != nil {
			s.Failed(err)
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

		intervalCh, stopInterval := s.NewTimer(s.Interval)

		var resetCh <-chan time.Time

		stopReset := func() {}
		if !nextReset.IsZero() {
			resetCh, stopReset = s.NewTimer(nextReset.Sub(current))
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
