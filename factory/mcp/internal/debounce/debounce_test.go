// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package debounce_test

import (
	"slices"
	"strconv"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/debounce"
)

const labeled = "labeled"

func start() time.Time { return time.Date(2026, 12, 12, 8, 0, 0, 0, time.UTC) }

func event(item, kind, action string, seq uint64) debounce.Event {
	return debounce.Event{
		Key:     debounce.Key{Repository: "r", Item: item, Kind: kind},
		Payload: "p" + strconv.FormatUint(seq, 10),
		Entry: debounce.Entry{
			Delivery: "d" + strconv.FormatUint(seq, 10), Action: action, ReceivedAt: "", HeadSHA: "", Seq: seq,
		},
		Window: debounce.DefaultWindow,
	}
}

func TestBurstArrivesAsOneBatchAfterQuietWindow(t *testing.T) {
	t.Parallel()

	batcher, now := debounce.New(), start()

	for seq, action := range []string{"opened", labeled, labeled, "edited"} {
		if out := batcher.Add(now, event("7", "pull_request", action, uint64(seq+1))); len(out) != 0 {
			t.Fatalf("event %d went out at once: %v", seq, out)
		}

		now = now.Add(9 * time.Second)
	}

	// The last event came 9 seconds ago, one second short of the window.
	if due := batcher.Due(now); len(due) != 0 {
		t.Fatalf("batch due before the window: %v", due)
	}

	due := batcher.Due(now.Add(time.Second))
	if len(due) != 1 {
		t.Fatalf("got %d batches, want 1", len(due))
	}

	got := due[0]
	if got.Count != 4 || got.FirstSeq != 1 || got.LastSeq != 4 || got.Latest.Entry.Seq != 4 || len(got.Earlier) != 3 {
		t.Fatalf("batch = %+v", got)
	}

	if want := []string{"opened", labeled, "edited"}; !slices.Equal(got.Actions, want) {
		t.Fatalf("actions = %v, want %v", got.Actions, want)
	}
}

func TestLongestDelayEndsASteadyStream(t *testing.T) {
	t.Parallel()

	batcher, now := debounce.New(), start()
	batcher.Add(now, event("", "push", "", 1))

	for seq := uint64(2); seq <= 7; seq++ {
		now = now.Add(9 * time.Second)
		batcher.Add(now, event("", "push", "", seq))
	}

	if due := batcher.Due(now); len(due) != 0 {
		t.Fatalf("batch due at 54 seconds: %v", due)
	}

	deadline, found := batcher.Next()
	if !found || !deadline.Equal(start().Add(debounce.MaxDelay)) {
		t.Fatalf("next = %v, %v; want the longest delay", deadline, found)
	}

	if due := batcher.Due(deadline); len(due) != 1 || due[0].Count != 7 {
		t.Fatalf("due at the longest delay = %+v", due)
	}

	if _, ok := batcher.Next(); ok {
		t.Fatal("a batch is still open")
	}
}

func TestShortestWindowAndImmediateEvents(t *testing.T) {
	t.Parallel()

	batcher, now := debounce.New(), start()

	short := event("7", "pull_request", labeled, 1)
	short.Window = 2 * time.Second
	batcher.Add(now, short)

	if due := batcher.Due(now.Add(2 * time.Second)); len(due) != 1 {
		t.Fatalf("a 2 second window left %d batches", len(due))
	}

	batcher.Add(now, event("7", "pull_request", labeled, 2))

	// A closed event sends the key's open batch first, then itself.
	out := batcher.Add(now, event("7", "pull_request", "closed", 3))
	if len(out) != 2 || out[0].LastSeq != 2 || out[1].Count != 1 || out[1].LastSeq != 3 {
		t.Fatalf("closed went out as %+v", out)
	}

	// A window of 0 sends the event alone.
	zero := event("", "push", "", 4)
	zero.Window = 0

	if out = batcher.Add(now, zero); len(out) != 1 || out[0].Count != 1 {
		t.Fatalf("window 0 went out as %+v", out)
	}
}

func TestOpenKeyLimitSendsTheOldestBatch(t *testing.T) {
	t.Parallel()

	batcher, now := debounce.New(), start()

	for i := range debounce.MaxKeys {
		now = now.Add(time.Millisecond)

		if out := batcher.Add(now, event(strconv.Itoa(i), "issues", "edited", uint64(i+1))); len(out) != 0 {
			t.Fatalf("key %d sent early: %v", i, out)
		}
	}

	// An event for a key that is already open does not count as a new key.
	if out := batcher.Add(now, event("5", "issues", "edited", 2000)); len(out) != 0 {
		t.Fatalf("known key sent a batch: %v", out)
	}

	out := batcher.Add(now, event("new", "issues", "edited", 2001))
	if len(out) != 1 || out[0].FirstSeq != 1 {
		t.Fatalf("the key past the limit sent %+v, want the oldest batch", out)
	}
}

func TestEarlierKeepsNewestEntriesAndCountsOmitted(t *testing.T) {
	t.Parallel()

	batcher, now := debounce.New(), start()

	for seq := uint64(1); seq <= 60; seq++ {
		batcher.Add(now, event("7", "pull_request_review_comment", "created", seq))
	}

	got := batcher.Due(now.Add(debounce.DefaultWindow))[0]
	if got.Count != 60 || len(got.Earlier) != debounce.MaxEarlier || got.Omitted != 9 || got.Earlier[0].Seq != 10 {
		t.Fatalf("count %d, earlier %d, omitted %d", got.Count, len(got.Earlier), got.Omitted)
	}
}

func TestCursorNeverPassesAnOpenBatchFirstEvent(t *testing.T) {
	t.Parallel()

	batcher, now := debounce.New(), start()
	batcher.Skip(1)
	batcher.Add(now, event("7", "pull_request", "opened", 2))
	batcher.Add(now, event("7", "pull_request", "edited", 3))

	other := event("", "push", "", 4)
	other.Window = 0
	batcher.Add(now, other)
	batcher.Skip(5)

	if got := batcher.Cursor(); got != 1 {
		t.Fatalf("cursor = %d with a batch open from 2, want 1", got)
	}

	batcher.Due(now.Add(debounce.DefaultWindow))

	if got := batcher.Cursor(); got != 5 {
		t.Fatalf("cursor = %d after the batch went out, want 5", got)
	}
}
