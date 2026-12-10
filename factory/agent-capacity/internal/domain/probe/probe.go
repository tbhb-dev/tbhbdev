// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package probe schedules capacity observations.
package probe

import (
	"context"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
)

// Source captures the current capacity readings.
type Source func(context.Context, time.Time) ([]capacity.Reading, error)

// Probe reads a source with a deadline.
type Probe struct {
	Source  Source
	Timeout time.Duration
}

// Once waits for one observation from the source.
func (p Probe) Once(ctx context.Context, now time.Time) ([]capacity.Reading, error) {
	ctx, cancel := context.WithTimeout(ctx, p.Timeout)
	defer cancel()

	return p.Source(ctx, now)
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

// Repeat probes immediately, then at the interval or the earliest pending reset.
func (p Probe) Repeat(
	ctx context.Context,
	interval time.Duration,
	onFailure func(error),
) {
	var nextReset time.Time

	for {
		started := time.Now()
		readings, err := p.Once(ctx, started)
		current := time.Now()

		if err != nil {
			onFailure(err)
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

		delay := interval
		if nextReset.After(current) {
			delay = min(delay, nextReset.Sub(current))
		} else {
			nextReset = time.Time{}
		}

		timer := time.NewTimer(delay)

		select {
		case <-ctx.Done():
			timer.Stop()

			return
		case <-timer.C:
		}
	}
}
