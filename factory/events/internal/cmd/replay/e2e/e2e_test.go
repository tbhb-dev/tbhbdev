// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package e2e_test replays the recorded corpus against the real intake handler.
package e2e_test

import (
	"bytes"
	"context"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"sync"
	"testing"
	"testing/fstest"
	"time"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/httpin"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/replay"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/intake"
)

const secret = "replay test secret"

// service starts the intake handler over an in-memory store and returns its URL and a Fetch over that store.
func service(t *testing.T) (string, replay.Fetch) {
	t.Helper()

	var (
		lock   sync.Mutex
		stored = map[string]envelope.Envelope{}
	)

	repositories, err := intake.ParseRepositories("*/*")
	if err != nil {
		t.Fatalf("parse repositories: %v", err)
	}

	github := intake.GitHub{
		Repositories: repositories,
		Logger:       slog.New(slog.DiscardHandler),
		Store: func(_ context.Context, event envelope.Envelope) error {
			lock.Lock()
			defer lock.Unlock()

			stored[event.Delivery] = event

			return nil
		},
	}

	server := httptest.NewServer(httpin.Public(github, []byte(secret)))
	t.Cleanup(server.Close)

	return server.URL, func(_ context.Context, delivery string) (replay.Message, error) {
		lock.Lock()
		defer lock.Unlock()

		event, found := stored[delivery]
		if !found {
			return replay.Message{}, replay.ErrNotStored
		}

		return replay.Message{Subject: event.Subject(), Header: event.Headers(), Body: event.Payload}, nil
	}
}

func file(data string) *fstest.MapFile {
	return &fstest.MapFile{Data: []byte(data), Mode: 0, ModTime: time.Time{}, Sys: nil}
}

func differs(report replay.Report) bool {
	return len(report.Bodies)+len(report.Subjects)+len(report.Headers)+len(report.Statuses) > 0
}

func replayOf(t *testing.T, corpus fstest.MapFS) replay.Report {
	t.Helper()

	url, fetch := service(t)

	report, err := replay.Run(t.Context(), http.DefaultClient, url, []byte(secret), corpus, fetch)
	if err != nil {
		t.Fatalf("replay: %v", err)
	}

	return report
}

// TestPublicCorpus replays the recorded corpus on every pull request.
func TestPublicCorpus(t *testing.T) {
	t.Parallel()

	url, fetch := service(t)

	report, err := replay.Run(
		t.Context(), http.DefaultClient, url, []byte(secret), os.DirFS("../../../../testdata/corpus"), fetch,
	)
	if err != nil {
		t.Fatalf("replay: %v", err)
	}

	if report.Posted < 20 || differs(report) {
		t.Errorf("replayed %d deliveries: %+v", report.Posted, report)
	}
}

// TestBodyBudget publishes the largest body unchanged, and answers 413 to a body over the budget and stores nothing.
func TestBodyBudget(t *testing.T) {
	t.Parallel()

	head, tail := []byte(`{"repository":{"full_name":"o/r"},"pad":"`), []byte(`"}`)

	for name, size := range map[string]int{"25 MB": 25 << 20, "over budget": envelope.MaxBody + 1} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			body := append(append(bytes.Clone(head), bytes.Repeat([]byte("x"), size-len(head)-len(tail))...), tail...)
			corpus := fstest.MapFS{
				"manifest.json": file(`[{"file":"big.json","event":"push","delivery":"big-1"}]`),
				"big.json":      file(string(body)),
			}

			report := replayOf(t, corpus)
			if report.Posted != 1 || differs(report) {
				t.Errorf("report %+v", report)
			}
		})
	}
}
