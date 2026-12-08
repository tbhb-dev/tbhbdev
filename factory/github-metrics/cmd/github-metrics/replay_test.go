// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"log/slog"
	"path/filepath"
	"strings"
	"testing"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/recorder"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/store"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/worker"
)

const jobBody = `{"action":"completed","repository":{"full_name":"example/widgets"},` +
	`"workflow_job":{"id":42,"conclusion":"success","created_at":"2026-11-15T11:59:45Z",` +
	`"started_at":"2026-11-15T12:00:00Z","completed_at":"2026-11-15T12:01:00Z"}}`

// process starts a worker over the store file like a service start would, drains
// the queue once, and returns how many jobs it recorded. A crash drops the
// process before the export, and the next start opens the same file.
func process(t *testing.T, path, delivery string, export bool) int {
	t.Helper()

	repo, err := store.Open(path)
	if err != nil {
		t.Fatal(err)
	}

	defer func() {
		closeErr := repo.Close()
		if closeErr != nil {
			t.Error(closeErr)
		}
	}()

	if delivery != "" {
		_, err = repo.Enqueue(delivery, "workflow_job", []byte(jobBody))
		if err != nil {
			t.Fatal(err)
		}
	}

	var logs bytes.Buffer

	provider := sdkmetric.NewMeterProvider()

	consumer, err := recorder.New(
		provider.Meter("test"), repo, repo, slog.New(slog.NewJSONHandler(&logs, nil)),
	)
	if err != nil {
		t.Fatal(err)
	}

	queueWorker := worker.New(repo, consumer, slog.New(slog.DiscardHandler))
	queueWorker.HoldUntilExported()

	err = queueWorker.Pass(t.Context())
	if err != nil {
		t.Fatal(err)
	}

	if export {
		queueWorker.Collect()
		queueWorker.Exported()
	}

	return strings.Count(logs.String(), "ci job finished")
}

func TestReplayAfterCrashRecordsClaimedJobAgain(t *testing.T) {
	t.Parallel()

	path := filepath.Join(t.TempDir(), "store.db")

	steps := []struct {
		name, delivery string
		export         bool
		want           int
	}{
		{"first start records", "d1", false, 1},
		{"restart before export records again", "", false, 1},
		{"restart that exports records once more", "", true, 1},
		{"restart after export has nothing", "", false, 0},
		{"later delivery of the job is a duplicate", "d2", true, 0},
	}

	for _, step := range steps {
		got := process(t, path, step.delivery, step.export)
		if got != step.want {
			t.Fatalf("%s: recorded %d jobs, want %d", step.name, got, step.want)
		}
	}
}
