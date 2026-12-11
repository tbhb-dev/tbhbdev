// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package worker_test

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"log/slog"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/store"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/worker"
)

const (
	maxQueueReads, batchSize = 10, 100
	removeFirst              = "remove 1"
	pullRequestEvent         = "pull_request"
	openedBody               = `{"repository":{"full_name":"example/widgets"},"action":"opened"}`
	badBody                  = "bad"
)

type queueStub struct {
	t       *testing.T
	pending func(int) ([]store.Entry, error)
	remove  func(uint64) error
	reads   int
}

func (q *queueStub) Pending(limit int) ([]store.Entry, error) {
	q.t.Helper()
	q.reads++

	// Bound broken drain loops during mutation checks.
	if q.reads > maxQueueReads {
		q.t.Fatal("worker kept reading the queue")
	}

	return q.pending(limit)
}

func (q *queueStub) Remove(seq uint64) error { return q.remove(seq) }

type recorderFunc func(context.Context, string, []byte) error

func (f recorderFunc) Record(ctx context.Context, event string, body []byte) error {
	return f(ctx, event, body)
}

type passCase struct {
	name, event, body, log string
	recordErr              error
	want                   []string
	queued                 int
}

func TestPass(t *testing.T) {
	t.Parallel()

	for _, test := range []passCase{
		{
			"record before remove", pullRequestEvent, openedBody, "", nil,
			[]string{"record " + pullRequestEvent + " " + openedBody, removeFirst},
			0,
		},
		{
			"raw body passed through", "ping", `{"action":`, "", nil,
			[]string{`record ping {"action":`, removeFirst},
			0,
		},
		{
			"recorder error kept", "ping\r\n", openedBody, "event=ping", store.ErrCorrupt,
			[]string{"record ping\r\n " + openedBody},
			1,
		},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			checkPass(t, test)
		})
	}
}

func TestPassDrainsBatches(t *testing.T) {
	t.Parallel()

	const total = batchSize + 1

	var removed, recorded uint64

	queue := queueStub{
		t:     t,
		reads: 0,
		pending: func(limit int) ([]store.Entry, error) {
			if limit != batchSize {
				t.Fatalf("limit = %d, want %d", limit, batchSize)
			}

			var entries []store.Entry

			for seq := removed + 1; seq <= total && len(entries) < limit; seq++ {
				entries = append(entries, store.Entry{
					Delivery: "d1", Event: pullRequestEvent, Body: []byte(openedBody), Seq: seq,
				})
			}

			return entries, nil
		},
		remove: func(seq uint64) error {
			removed++

			if seq != removed || recorded != removed {
				t.Fatalf("Remove(%d): removed = %d, recorded = %d", seq, removed, recorded)
			}

			return nil
		},
	}
	consumer := worker.New(&queue, recorderFunc(func(_ context.Context, _ string, _ []byte) error {
		recorded++

		return nil
	}), slog.New(slog.DiscardHandler))

	err := consumer.Pass(t.Context())
	if err != nil || recorded != total || removed != total || queue.reads != 3 {
		t.Fatalf(
			"Pass: %v, recorded = %d, removed = %d, reads = %d",
			err,
			recorded,
			removed,
			queue.reads,
		)
	}
}

func TestPassRecorderRetry(t *testing.T) {
	t.Parallel()

	for _, passes := range []int{1, 2} {
		t.Run(fmt.Sprintf("passes %d", passes), func(t *testing.T) {
			t.Parallel()

			testRecorderRetry(t, passes)
		})
	}
}

func testRecorderRetry(t *testing.T, passes int) {
	t.Helper()

	queue, err := store.Open(filepath.Join(t.TempDir(), "queue.db"))
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(func() {
		closeErr := queue.Close()
		if closeErr != nil {
			t.Error(closeErr)
		}
	})

	for _, body := range []string{openedBody, openedBody + " "} {
		_, err = queue.Enqueue(body, pullRequestEvent, []byte(body))
		if err != nil {
			t.Fatal(err)
		}
	}

	var records int

	recordErr := store.ErrCorrupt
	consumer := worker.New(queue, recorderFunc(func(_ context.Context, _ string, _ []byte) error {
		records++

		return recordErr
	}), slog.New(slog.DiscardHandler))

	for range passes {
		err = consumer.Pass(t.Context())
		if err != nil {
			t.Fatal(err)
		}

		recordErr = nil
	}

	entries, err := queue.Pending(batchSize)
	if err != nil || len(entries) != 2*(2-passes) || records != 2*passes {
		t.Fatalf("pending: %v, entries = %v, records = %d", err, entries, records)
	}
}

func TestStoreErrorStops(t *testing.T) {
	t.Parallel()

	errStore := store.ErrCorrupt

	for _, operation := range []string{"pending", "remove"} {
		t.Run(operation, func(t *testing.T) {
			t.Parallel()

			var reads, records, removes int

			queue := queueStub{
				t:     t,
				reads: 0,
				pending: func(int) ([]store.Entry, error) {
					reads++

					if operation == "pending" {
						return nil, errStore
					}

					return twoEntries(), nil
				},
				remove: func(uint64) error {
					removes++

					return errStore
				},
			}
			consumer := worker.New(&queue, countRecords(&records), slog.New(slog.DiscardHandler))

			err := consumer.Run(t.Context(), time.Second)
			want := 0

			if operation == "remove" {
				want = 1
			}

			if !errors.Is(err, errStore) || reads != 1 || records != want || removes != want {
				t.Fatalf(
					"Run: %v, reads = %d, records = %d, removes = %d",
					err,
					reads,
					records,
					removes,
				)
			}
		})
	}
}

func TestRunPollsAndCancelStops(t *testing.T) {
	t.Parallel()

	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()

		var reads atomic.Int32

		queue := queueStub{
			t:     t,
			reads: 0,
			pending: func(int) ([]store.Entry, error) {
				reads.Add(1)

				return nil, nil
			},
			remove: func(uint64) error {
				t.Error("unexpected Remove")

				return nil
			},
		}
		consumer := worker.New(
			&queue,
			recorderFunc(func(_ context.Context, _ string, _ []byte) error {
				t.Error("unexpected record")

				return nil
			}),
			slog.New(slog.DiscardHandler),
		)
		done := make(chan error, 1)

		go func() { done <- consumer.Run(ctx, time.Second) }()

		synctest.Wait()

		if got := reads.Load(); got != 1 {
			t.Fatalf("startup reads = %d, want 1", got)
		}

		time.Sleep(time.Second)
		synctest.Wait()

		if got := reads.Load(); got != 2 {
			t.Fatalf("reads after poll = %d, want 2", got)
		}

		cancel()

		err := <-done
		if got := reads.Load(); err != nil || got != 2 {
			t.Fatalf("cancel: %v, reads = %d", err, got)
		}
	})
}

func TestCancelDuringBatchStops(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()

	var records, removes int

	queue := queueStub{
		t:     t,
		reads: 0,
		pending: func(int) ([]store.Entry, error) {
			return twoEntries(), nil
		},
		remove: func(uint64) error {
			removes++

			return nil
		},
	}
	consumer := worker.New(
		&queue,
		recorderFunc(func(_ context.Context, _ string, _ []byte) error {
			records++

			cancel()

			return nil
		}),
		slog.New(slog.DiscardHandler),
	)

	err := consumer.Pass(ctx)
	if err != nil || records != 1 || removes != 1 {
		t.Fatalf("cancel: %v, records = %d, removes = %d", err, records, removes)
	}
}

func twoEntries() []store.Entry {
	return []store.Entry{
		{Delivery: "d1", Event: pullRequestEvent, Body: []byte(openedBody), Seq: 1},
		{Delivery: "d2", Event: pullRequestEvent, Body: []byte(openedBody), Seq: 2},
	}
}

func countRecords(records *int) recorderFunc {
	return func(_ context.Context, _ string, _ []byte) error {
		*records++

		return nil
	}
}

func checkPass(t *testing.T, test passCase) {
	t.Helper()

	var calls []string

	var logs bytes.Buffer

	entries := []store.Entry{
		{Delivery: "d1", Event: test.event, Body: []byte(test.body), Seq: 1},
	}
	queue := queueStub{
		t:       t,
		reads:   0,
		pending: func(int) ([]store.Entry, error) { return entries, nil },
		remove: func(seq uint64) error {
			calls = append(calls, fmt.Sprintf("remove %d", seq))
			entries = nil

			return nil
		},
	}
	recorder := recorderFunc(func(_ context.Context, event string, body []byte) error {
		calls = append(calls, "record "+event+" "+string(body))

		return test.recordErr
	})

	err := worker.New(&queue, recorder, slog.New(slog.NewTextHandler(&logs, nil))).
		Pass(t.Context())
	if err != nil || !reflect.DeepEqual(calls, test.want) ||
		!strings.Contains(logs.String(), test.log) {
		t.Fatalf("Pass: %v, calls = %v, logs = %q", err, calls, logs.String())
	}

	if len(entries) != test.queued {
		t.Fatalf("queued = %d, want %d", len(entries), test.queued)
	}

	if test.queued != 0 &&
		(strings.Count(logs.String(), "level=WARN") != 1 || strings.Contains(logs.String(), test.body)) {
		t.Fatalf("expected one warning without the body, logs = %q", logs.String())
	}
}

type memQueue struct {
	entries []store.Entry
}

func (q *memQueue) Pending(limit int) ([]store.Entry, error) {
	return slices.Clone(q.entries[:min(limit, len(q.entries))]), nil
}

func (q *memQueue) Remove(seq uint64) error {
	q.entries = slices.DeleteFunc(q.entries, func(entry store.Entry) bool {
		return entry.Seq == seq
	})

	return nil
}

func TestFailingHeadDoesNotBlockQueue(t *testing.T) {
	t.Parallel()

	queue := &memQueue{
		entries: []store.Entry{
			{Delivery: "d1", Event: pullRequestEvent, Body: []byte(badBody), Seq: 1},
			{Delivery: "d2", Event: pullRequestEvent, Body: []byte("ok-2"), Seq: 2},
			{Delivery: "d3", Event: pullRequestEvent, Body: []byte("ok-3"), Seq: 3},
			{Delivery: "d4", Event: pullRequestEvent, Body: []byte("ok-4"), Seq: 4},
		},
	}

	var recorded []string

	consumer := worker.New(queue, recorderFunc(func(_ context.Context, _ string, body []byte) error {
		if string(body) == badBody {
			return store.ErrCorrupt
		}

		recorded = append(recorded, string(body))

		return nil
	}), slog.New(slog.DiscardHandler))

	err := consumer.Pass(t.Context())
	if err != nil {
		t.Fatalf("Pass: %v", err)
	}

	wantRecorded := []string{"ok-2", "ok-3", "ok-4"}
	if !reflect.DeepEqual(recorded, wantRecorded) {
		t.Fatalf("recorded = %v, want %v", recorded, wantRecorded)
	}

	if len(queue.entries) != 1 || queue.entries[0].Seq != 1 {
		t.Fatalf("remaining entries = %+v, want only seq 1", queue.entries)
	}
}

func TestFailingFullBatchDoesNotBlockLaterEntries(t *testing.T) {
	t.Parallel()

	const validCount = 3

	entries := make([]store.Entry, 0, batchSize+validCount)
	for seq := uint64(1); seq <= batchSize+validCount; seq++ {
		body := badBody
		if seq > batchSize {
			body = fmt.Sprintf("ok-%d", seq)
		}

		entries = append(entries, store.Entry{
			Delivery: fmt.Sprintf("d%d", seq),
			Event:    pullRequestEvent,
			Body:     []byte(body),
			Seq:      seq,
		})
	}

	queue := &memQueue{entries: entries}

	var attempts int

	var recorded []string

	consumer := worker.New(queue, recorderFunc(func(_ context.Context, _ string, body []byte) error {
		attempts++

		if string(body) == badBody {
			return store.ErrCorrupt
		}

		recorded = append(recorded, string(body))

		return nil
	}), slog.New(slog.DiscardHandler))

	err := consumer.Pass(t.Context())
	if err != nil {
		t.Fatalf("Pass: %v", err)
	}

	wantRecorded := []string{"ok-101", "ok-102", "ok-103"}
	if !reflect.DeepEqual(recorded, wantRecorded) {
		t.Fatalf("recorded = %v, want %v", recorded, wantRecorded)
	}

	if attempts != batchSize+validCount || len(queue.entries) != batchSize {
		t.Fatalf(
			"attempts = %d (want %d), remaining = %d (want %d)",
			attempts,
			batchSize+validCount,
			len(queue.entries),
			batchSize,
		)
	}
}

func TestFailedRecordWarningsRateLimited(t *testing.T) {
	t.Parallel()

	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()

		queue := &memQueue{
			entries: []store.Entry{
				{Delivery: "d1", Event: pullRequestEvent, Body: []byte(openedBody), Seq: 1},
			},
		}

		var logs bytes.Buffer

		var attempts atomic.Int32

		consumer := worker.New(
			queue,
			recorderFunc(func(_ context.Context, _ string, _ []byte) error {
				attempts.Add(1)

				return store.ErrCorrupt
			}),
			slog.New(slog.NewTextHandler(&logs, nil)),
		)
		done := make(chan error, 1)

		go func() { done <- consumer.Run(ctx, time.Second) }()

		synctest.Wait()
		time.Sleep(2*time.Minute - time.Millisecond)
		synctest.Wait()

		cancel()

		err := <-done
		if err != nil {
			t.Fatalf("Run: %v", err)
		}

		const wantAttempts = 120
		if got := attempts.Load(); got != wantAttempts {
			t.Fatalf("attempts = %d, want %d", got, wantAttempts)
		}

		warnings := strings.Count(logs.String(), "level=WARN")
		if warnings != 2 {
			t.Fatalf("warnings = %d, want 2; logs = %q", warnings, logs.String())
		}

		if !strings.Contains(logs.String(), "suppressed=59") {
			t.Fatalf("expected suppressed failure count in warning, logs = %q", logs.String())
		}
	})
}

func heldQueue() *memQueue {
	return &memQueue{
		entries: []store.Entry{
			{Delivery: "d1", Event: pullRequestEvent, Body: []byte("ok-1"), Seq: 1},
			{Delivery: "d2", Event: pullRequestEvent, Body: []byte("ok-2"), Seq: 2},
		},
	}
}

func heldWorker(queue worker.Queue, records *int) *worker.Worker {
	consumer := worker.New(queue, countRecords(records), slog.New(slog.DiscardHandler))
	consumer.HoldUntilExported()

	return consumer
}

func TestCrashBeforeExportKeepsEntries(t *testing.T) {
	t.Parallel()

	queue := heldQueue()

	var records int

	consumer := heldWorker(queue, &records)

	err := consumer.Pass(t.Context())
	if err != nil {
		t.Fatalf("Pass: %v", err)
	}

	// A crash here drops the worker and its counters. The store keeps both entries.
	if records != 2 || len(queue.entries) != 2 {
		t.Fatalf("records = %d, queued = %d, want 2 and 2", records, len(queue.entries))
	}

	// The next pass in the same process does not count the held entries twice.
	err = consumer.Pass(t.Context())
	if err != nil || records != 2 {
		t.Fatalf("second Pass: err = %v, records = %d, want nil and 2", err, records)
	}

	// A restarted worker records them again from the store.
	var restarted int

	err = heldWorker(queue, &restarted).Pass(t.Context())
	if err != nil || restarted != 2 {
		t.Fatalf("restart Pass: err = %v, records = %d, want nil and 2", err, restarted)
	}
}

func TestBadEndpointKeepsEntriesUntilExport(t *testing.T) {
	t.Parallel()

	queue := heldQueue()

	var records int

	consumer := heldWorker(queue, &records)

	err := consumer.Pass(t.Context())
	if err != nil {
		t.Fatalf("Pass: %v", err)
	}

	// An export that fails never calls Exported, so the entries stay queued.
	if got := consumer.Collect(); got != 2 || len(queue.entries) != 2 {
		t.Fatalf("collected = %d, queued = %d, want 2 and 2", got, len(queue.entries))
	}

	// The next export succeeds and covers what the failed one did.
	consumer.Collect()
	consumer.Exported()

	if len(queue.entries) != 0 {
		t.Fatalf("queued after export = %+v, want none", queue.entries)
	}
}

func TestExportKeepsEntriesRecordedAfterCollection(t *testing.T) {
	t.Parallel()

	queue := heldQueue()
	late := queue.entries[1]
	queue.entries = queue.entries[:1]

	var records int

	consumer := heldWorker(queue, &records)

	err := consumer.Pass(t.Context())
	if err != nil {
		t.Fatalf("Pass: %v", err)
	}

	consumer.Collect()

	queue.entries = append(queue.entries, late)

	err = consumer.Pass(t.Context())
	if err != nil {
		t.Fatalf("Pass: %v", err)
	}

	consumer.Exported()

	if len(queue.entries) != 1 || queue.entries[0].Seq != late.Seq {
		t.Fatalf("queued after export = %+v, want only seq %d", queue.entries, late.Seq)
	}
}

// exportingQueue runs a hook after it copies a batch, as an export on the
// exporter goroutine can between the copy and the worker reading the batch.
type exportingQueue struct {
	afterCopy func()
	queue     *memQueue
}

func (q *exportingQueue) Remove(seq uint64) error { return q.queue.Remove(seq) }

func (q *exportingQueue) Pending(limit int) ([]store.Entry, error) {
	entries, err := q.queue.Pending(limit)
	if q.afterCopy != nil {
		hook := q.afterCopy
		q.afterCopy = nil

		hook()
	}

	return entries, err
}

func TestExportDuringPollDoesNotCountTwice(t *testing.T) {
	t.Parallel()

	queue := &exportingQueue{afterCopy: nil, queue: heldQueue()}

	var records int

	consumer := heldWorker(queue, &records)

	err := consumer.Pass(t.Context())
	if err != nil || records != 2 {
		t.Fatalf("first Pass: err = %v, records = %d, want nil and 2", err, records)
	}

	// The next poll copies both entries, then an export removes them.
	queue.afterCopy = func() {
		consumer.Collect()
		consumer.Exported()
	}

	err = consumer.Pass(t.Context())
	if err != nil || records != 2 || len(queue.queue.entries) != 0 {
		t.Fatalf(
			"second Pass: err = %v, records = %d, queued = %d, want nil, 2 and 0",
			err, records, len(queue.queue.entries),
		)
	}
}
