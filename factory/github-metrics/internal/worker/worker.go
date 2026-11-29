// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package worker consumes signed webhook bodies from the store queue.
package worker

import (
	"context"
	"fmt"
	"log/slog"
	"strings"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/store"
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
	suppressed int
}

// New connects a queue to its recorder.
func New(queue Queue, recorder Recorder, log *slog.Logger) *Worker {
	return &Worker{
		queue:      queue,
		recorder:   recorder,
		log:        log,
		lastWarn:   time.Time{},
		suppressed: 0,
	}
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
// removes an entry; failed entries stay queued and are skipped for the rest of
// the pass, then retried on the next pass. A store error is returned to the
// caller.
func (w *Worker) Pass(ctx context.Context) error {
	failed := make(map[uint64]struct{})

	for ctx.Err() == nil {
		entries, err := w.queue.Pending(len(failed) + batchSize)
		if err != nil {
			return fmt.Errorf("worker pending: %w", err)
		}

		attempted, err := w.drainBatch(ctx, entries, failed)
		if err != nil || !attempted {
			return err
		}
	}

	return nil
}

func (w *Worker) drainBatch(
	ctx context.Context,
	entries []store.Entry,
	failed map[uint64]struct{},
) (bool, error) {
	attempted := false

	for _, entry := range entries {
		if _, skip := failed[entry.Seq]; skip {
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

		err := w.queue.Remove(entry.Seq)
		if err != nil {
			return false, fmt.Errorf("worker remove: %w", err)
		}
	}

	return attempted, nil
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
