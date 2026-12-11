// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package worker consumes signed webhook bodies from the store queue.
package worker

import (
	"context"
	"fmt"
	"log/slog"
	"maps"
	"strings"
	"sync"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/store"
)

const (
	batchSize    = 100
	warnInterval = time.Minute
)

// Recorder records a queued event, without a telemetry dependency.
type Recorder interface {
	Record(ctx context.Context, event string, body []byte) error
}

// Queue is the part of the store that a worker consumes.
type Queue interface {
	Pending(limit int) ([]store.Entry, error)
	Remove(seq uint64) error
}

// Worker records events and removes consumed queue entries.
type Worker struct {
	queue      Queue
	recorder   Recorder
	log        *slog.Logger
	lastWarn   time.Time
	held       map[uint64]struct{}
	covered    []uint64
	suppressed int
	mu         sync.Mutex
	hold       bool
}

// New connects a queue to its recorder.
func New(queue Queue, recorder Recorder, log *slog.Logger) *Worker {
	return &Worker{
		queue:      queue,
		recorder:   recorder,
		log:        log,
		lastWarn:   time.Time{},
		held:       make(map[uint64]struct{}),
		covered:    nil,
		suppressed: 0,
		mu:         sync.Mutex{},
		hold:       false,
	}
}

// HoldUntilExported keeps each recorded entry in the queue until Exported
// confirms an export that covered it. The counters live in memory until the
// periodic export, so a crash or a failing endpoint before then would lose
// entries that were already removed. Call it before Run.
func (w *Worker) HoldUntilExported() {
	w.mu.Lock()
	defer w.mu.Unlock()

	w.hold = true
}

// Collect notes the entries recorded so far, which the metric collection now
// starting includes, and returns their count. It runs before the collection
// reads the counters.
func (w *Worker) Collect() int64 {
	w.mu.Lock()
	defer w.mu.Unlock()

	w.covered = w.covered[:0]
	for seq := range w.held {
		w.covered = append(w.covered, seq)
	}

	return int64(len(w.covered))
}

// Exported removes the entries that the last Collect noted, after the export
// of that collection succeeded. An entry that can't be removed stays held for
// the next export.
func (w *Worker) Exported() {
	w.mu.Lock()
	defer w.mu.Unlock()

	for _, seq := range w.covered {
		err := w.queue.Remove(seq)
		if err != nil {
			w.log.Warn("removing exported entry failed", "error", err)

			continue
		}

		delete(w.held, seq)
	}

	w.covered = w.covered[:0]
}

// Run drains the queue at startup and each interval, until cancel or a store error.
func (w *Worker) Run(ctx context.Context, interval time.Duration) error {
	ticker := time.NewTicker(interval)
	defer ticker.Stop()

	for {
		err := w.Pass(ctx)
		if err != nil {
			return err
		}

		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
		}
	}
}

// Pass drains batches until the queue holds only entries that failed in this
// pass, on context cancel, or on a store error. Only a successful record
// removes an entry, or holds it until an export; failed entries stay queued and are skipped for the rest of
// the pass, then retried on the next pass. A store error is returned to the
// caller.
func (w *Worker) Pass(ctx context.Context) error {
	failed := make(map[uint64]struct{})

	for ctx.Err() == nil {
		// Snapshot the held entries before reading the queue. An export that
		// removes an entry after this read can't make the batch record it again.
		held := w.heldSnapshot()

		entries, err := w.queue.Pending(len(failed) + len(held) + batchSize)
		if err != nil {
			return fmt.Errorf("worker pending: %w", err)
		}

		attempted, err := w.drainBatch(ctx, entries, failed, held)
		if err != nil || !attempted {
			return err
		}
	}

	return nil
}

func (w *Worker) drainBatch(
	ctx context.Context,
	entries []store.Entry,
	failed, held map[uint64]struct{},
) (bool, error) {
	attempted := false

	for _, entry := range entries {
		_, failedBefore := failed[entry.Seq]
		_, heldBefore := held[entry.Seq]

		if failedBefore || heldBefore {
			continue
		}

		select {
		case <-ctx.Done():
			return false, nil
		default:
		}

		attempted = true

		if !w.record(ctx, entry) {
			failed[entry.Seq] = struct{}{}

			continue
		}

		if w.holdEntry(entry.Seq) {
			continue
		}

		err := w.queue.Remove(entry.Seq)
		if err != nil {
			return false, fmt.Errorf("worker remove: %w", err)
		}
	}

	return attempted, nil
}

// heldSnapshot copies the held entries. Only the worker adds to the set, so a
// snapshot taken before a queue read covers every held entry that read returns.
func (w *Worker) heldSnapshot() map[uint64]struct{} {
	w.mu.Lock()
	defer w.mu.Unlock()

	return maps.Clone(w.held)
}

// holdEntry keeps a recorded entry queued when the worker waits for exports.
func (w *Worker) holdEntry(seq uint64) bool {
	w.mu.Lock()
	defer w.mu.Unlock()

	if w.hold {
		w.held[seq] = struct{}{}
	}

	return w.hold
}

func (w *Worker) record(ctx context.Context, entry store.Entry) bool {
	// The claims that recording makes belong to this entry, so a replay of it
	// after a crash records again, once the worker holds entries until an export.
	err := w.recorder.Record(store.WithOwner(ctx, entry.Seq), entry.Event, entry.Body)
	if err == nil {
		return true
	}

	now := time.Now()
	if !w.lastWarn.IsZero() && now.Sub(w.lastWarn) < warnInterval {
		w.suppressed++

		return false
	}

	w.log.WarnContext(
		ctx,
		"recording failed",
		"event", oneLine(entry.Event),
		"suppressed", w.suppressed,
	)
	w.lastWarn = now
	w.suppressed = 0

	return false
}

func oneLine(
	s string,
) string {
	return strings.ReplaceAll(strings.ReplaceAll(s, "\n", ""), "\r", "")
}
