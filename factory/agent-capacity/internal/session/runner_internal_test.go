// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

func TestReadingRetriesAfterReset(t *testing.T) {
	t.Parallel()
	fixtureValue := setup(t, vendorClaude)
	now := fixtureValue.clock.Now()
	reset := now.Add(2*readingInterval + 3*statusInterval + time.Second)
	snapshot := spool.Snapshot{
		Vendor: vendorClaude, Account: fixtureAlias, ObservedAt: now,
		Data: json.RawMessage(fmt.Sprintf(`{"seven_day":{"used_percentage":100,"resets_at":%d}}`, reset.Unix())),
	}
	must(t, spool.Write(fixtureValue.options.SpoolDir, snapshot))
	path := filepath.Join(fixtureValue.options.SpoolDir, "claude-sample.json")
	must(t, os.Chtimes(path, now, now))

	restarts := make([]time.Time, restartMaximum-1)
	for i := range restarts {
		restarts[i] = now.Add(-restartWindow + 2*statusInterval)
	}

	writeRestartHistory(t, fixtureValue, restarts)

	var control fakeControl

	control.EndClaude = true
	fixtureValue.control(t, control)
	_, exhausted := fixtureValue.run(t)
	fixtureValue.until(t, func() bool { return len(exhausted) != 0 })

	if <-exhausted != 1 || fixtureValue.status(t).Reason != reasonRestartLimit {
		t.Fatal("exhausting the budget did not request a retry")
	}

	fixtureValue.clock.advance(statusInterval)
	checkRunnerExit(t, fixtureValue, 1)

	if len(fixtureValue.calls(t)) != 2 {
		t.Fatal("vendor relaunched while the budget was exhausted")
	}

	control.EndClaude = false
	fixtureValue.control(t, control)
	fixtureValue.clock.advance(statusInterval + time.Second)
	cancel, result := fixtureValue.run(t)
	fixtureValue.until(t, func() bool { return fixtureValue.status(t).Phase == phaseRunning })
	fixtureValue.clock.advance(readingInterval)
	fixtureValue.until(t, func() bool { return fixtureValue.status(t).Reason == reasonReadingRestart })
	fixtureValue.clock.advance(statusInterval)
	fixtureValue.until(t, func() bool { return fixtureValue.status(t).Phase == phaseRunning })
	fixtureValue.clock.advance(readingInterval)
	fixtureValue.until(t, func() bool { return fixtureValue.status(t).Reason == reasonReadingUnavailable })

	// Step past the reset, while the next launch is still backed off.
	steps, calls := fixtureValue.clock.steps.Load(), len(fixtureValue.calls(t))
	fixtureValue.clock.advance(statusInterval - time.Second)
	fixtureValue.until(t, func() bool { return fixtureValue.clock.steps.Load() >= steps+3 || len(result) != 0 })

	if len(result) != 0 || len(fixtureValue.calls(t)) != calls {
		t.Fatal("runner exited or retried before the backoff elapsed")
	}

	snapshot.ObservedAt = fixtureValue.clock.Now().Add(time.Second)
	snapshot.Data = json.RawMessage(fmt.Sprintf(
		`{"seven_day":{"used_percentage":0,"resets_at":%d}}`, reset.Add(7*24*time.Hour).Unix(),
	))
	control.Snapshot = &snapshot
	fixtureValue.control(t, control)
	fixtureValue.clock.advance(time.Second)
	fixtureValue.until(t, func() bool {
		got, failures, err := spool.Read(fixtureValue.options.SpoolDir, vendorClaude)

		return err == nil && len(failures) == 0 && len(got) == 1 && got[0].ObservedAt.Equal(snapshot.ObservedAt) &&
			bytes.Equal(got[0].Data, snapshot.Data)
	})
	cancel()

	if <-result != 1 {
		t.Fatal("interrupted runner reported success")
	}
}

func TestReadingRestartStartsAtFifteenMinutes(t *testing.T) {
	t.Parallel()
	checkRestartBoundary(t, 15*time.Minute, reasonReadingRestart, false)
}

func TestScheduledRestartStartsAtSixDays(t *testing.T) {
	t.Parallel()
	checkRestartBoundary(t, 6*24*time.Hour, reasonScheduled, true)
}

// checkRestartBoundary expects the runner to stay up one second before the interval and to restart at the interval.
// The scheduled case sets the reading time to the current time before each call, so only the session age can restart.
func checkRestartBoundary(t *testing.T, interval time.Duration, reason string, scheduled bool) {
	t.Helper()

	fixtureValue := setup(t, vendorClaude)
	state := stateFor(t, fixtureValue)
	state.started, state.readingAt = state.clock.Now(), state.clock.Now()
	state.nextCheck = state.clock.Now().Add(time.Hour)

	advance := func(d time.Duration) {
		fixtureValue.clock.advance(d)

		if scheduled {
			state.readingAt = state.clock.Now()
		}
	}

	advance(interval - time.Second)

	if code, done := state.considerRestart(); code != 0 || done || state.status.Reason != "" ||
		len(state.status.Restarts) != 0 {
		t.Fatal("restart before the boundary", code, done, state.status.Reason)
	}

	advance(time.Second)

	if code, done := state.considerRestart(); code != 0 || done || state.status.Reason != reason ||
		len(state.status.Restarts) != 1 {
		t.Fatal("no restart at the boundary", code, done, state.status.Reason)
	}

	if !state.nextCheck.Equal(state.clock.Now().Add(statusInterval)) {
		t.Fatal("status check did not back off", state.nextCheck)
	}

	fixtureValue.clock.advance(statusInterval)

	if code, done := state.statusCheck(); code != 0 || done || state.check == nil {
		t.Fatal("status check did not start after the backoff", code, done)
	}
}
