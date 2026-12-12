// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package debounce groups a burst of events for one key into one batch and tracks the stream cursor that is safe to
// save while batches are open. Callers pass the time in, so the package keeps no clock.
package debounce

import (
	"cmp"
	"slices"
	"time"
)

const (
	// DefaultWindow is the quiet time that ends a batch.
	DefaultWindow = 10 * time.Second
	// MaxDelay is the longest a batch stays open from its first event.
	MaxDelay = 60 * time.Second
	// MaxKeys is the most keys with an open batch.
	MaxKeys = 1000
	// MaxEarlier is the most older events a batch lists.
	MaxEarlier = 50
)

// Key groups events: the repository, the pull request or issue number (empty for none), and the event kind.
type Key struct {
	Repository string
	Item       string
	Kind       string
}

// Entry is the part of an older event that a batch keeps.
type Entry struct {
	Delivery   string
	Action     string
	ReceivedAt string
	HeadSHA    string
	Seq        uint64
}

// Event is one matched stream event. Window is the shortest debounce window of the subscriptions that match it.
type Event struct {
	Key     Key
	Payload string
	Entry   Entry
	Window  time.Duration
}

// Batch is the events of one key that go out as one channel event.
type Batch struct {
	// Earlier lists the older events, oldest first, and keeps at most MaxEarlier of them.
	Earlier []Entry
	// Actions are the distinct actions in arrival order.
	Actions []string
	Latest  Event
	// Omitted counts the older events that Earlier no longer lists.
	Omitted  int
	Count    int
	FirstSeq uint64
	LastSeq  uint64
}

type pending struct {
	firstAt time.Time
	lastAt  time.Time
	batch   Batch
	window  time.Duration
}

// Batcher holds the open batches. It is not safe for concurrent use.
type Batcher struct {
	open map[Key]*pending
	high uint64
}

// New returns an empty Batcher.
func New() *Batcher {
	return &Batcher{open: map[Key]*pending{}, high: 0}
}

// Add takes an event that arrived at now and returns the batches that go out at once, in order: the oldest open batch
// when the key limit forces it out, then the key's open batch and the event when the event is not held. A window of
// 0 and a pull request that closed are not held.
func (b *Batcher) Add(now time.Time, event Event) []Batch {
	b.high = max(b.high, event.Entry.Seq)

	var out []Batch

	current, exists := b.open[event.Key]
	if !exists && len(b.open) >= MaxKeys {
		out = b.flushOldest(out)
	}

	if event.Window <= 0 || (event.Key.Kind == "pull_request" && event.Entry.Action == "closed") {
		if exists {
			out = append(out, b.flush(event.Key, current))
		}

		return append(out, newBatch(event))
	}

	if !exists {
		b.open[event.Key] = &pending{batch: newBatch(event), firstAt: now, lastAt: now, window: event.Window}

		return out
	}

	current.lastAt, current.window = now, event.Window
	current.batch = current.batch.with(event)

	return out
}

// Skip records a sequence that no session sees, such as an event that no subscription matches or a duplicate, so the
// cursor can pass it.
func (b *Batcher) Skip(seq uint64) {
	b.high = max(b.high, seq)
}

// Due returns the batches whose quiet window or longest delay has passed at now, oldest first.
func (b *Batcher) Due(now time.Time) []Batch {
	out := make([]Batch, 0, len(b.open))

	for key, current := range b.open {
		if !now.Before(current.deadline()) {
			out = append(out, b.flush(key, current))
		}
	}

	slices.SortFunc(out, func(a, c Batch) int { return cmp.Compare(a.FirstSeq, c.FirstSeq) })

	return out
}

// Next returns the time the first open batch is due, and false when none is open.
func (b *Batcher) Next() (time.Time, bool) {
	var next time.Time

	for _, current := range b.open {
		if deadline := current.deadline(); next.IsZero() || deadline.Before(next) {
			next = deadline
		}
	}

	return next, !next.IsZero()
}

// Cursor returns the last sequence that is safe to save: the highest sequence seen, but never past the first event of
// an open batch.
func (b *Batcher) Cursor() uint64 {
	cursor := b.high

	for _, current := range b.open {
		cursor = min(cursor, current.batch.FirstSeq-1)
	}

	return cursor
}

func (o *pending) deadline() time.Time {
	return minTime(o.lastAt.Add(o.window), o.firstAt.Add(MaxDelay))
}

func (b *Batcher) flush(key Key, current *pending) Batch {
	delete(b.open, key)

	return current.batch
}

func (b *Batcher) flushOldest(out []Batch) []Batch {
	var (
		oldest Key
		first  *pending
	)

	for key, current := range b.open {
		if first == nil || current.firstAt.Before(first.firstAt) ||
			(current.firstAt.Equal(first.firstAt) && current.batch.FirstSeq < first.batch.FirstSeq) {
			oldest, first = key, current
		}
	}

	if first == nil {
		return out
	}

	return append(out, b.flush(oldest, first))
}

func newBatch(event Event) Batch {
	return Batch{
		Latest: event, Earlier: nil, Actions: []string{event.Entry.Action}, Omitted: 0, Count: 1,
		FirstSeq: event.Entry.Seq, LastSeq: event.Entry.Seq,
	}
}

// with returns the batch with the newer event added; the old latest event joins Earlier.
func (b Batch) with(event Event) Batch {
	earlier := append(slices.Clone(b.Earlier), b.Latest.Entry)
	if len(earlier) > MaxEarlier {
		earlier = earlier[1:]
		b.Omitted++
	}

	b.Earlier, b.Latest, b.Count, b.LastSeq = earlier, event, b.Count+1, event.Entry.Seq
	if !slices.Contains(b.Actions, event.Entry.Action) {
		b.Actions = append(slices.Clone(b.Actions), event.Entry.Action)
	}

	return b
}

func minTime(a, b time.Time) time.Time {
	if b.Before(a) {
		return b
	}

	return a
}
