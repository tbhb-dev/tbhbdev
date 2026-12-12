// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package serve

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

var errRefused = errors.New("connection refused")

// TestRetryAfterAFailedDial fails the first dial and expects a second attempt to succeed.
func TestRetryAfterAFailedDial(t *testing.T) {
	t.Parallel()

	calls := 0

	dial := func(context.Context) error {
		calls++
		if calls == 1 {
			return errRefused
		}

		return nil
	}

	err := retry(t.Context(), dial, time.Millisecond)
	if err != nil || calls != 2 {
		t.Fatalf("retry: error %v after %d dials, want nil after 2", err, calls)
	}
}

// TestRetryGivesUp returns the last dial error once the attempts run out.
func TestRetryGivesUp(t *testing.T) {
	t.Parallel()

	err := retry(t.Context(), func(context.Context) error { return errRefused }, time.Millisecond)
	if !errors.Is(err, errRefused) {
		t.Fatalf("retry: error %v, want %v", err, errRefused)
	}
}

// TestHealthzFollowsTheWorker expects 503 while the worker is down and 200 once it runs.
func TestHealthzFollowsTheWorker(t *testing.T) {
	t.Parallel()

	running := false
	handler := Handler("dev", func() bool { return running })

	for _, want := range []int{http.StatusServiceUnavailable, http.StatusOK} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/healthz", nil)
		rec := httptest.NewRecorder()

		handler.ServeHTTP(rec, req)

		if rec.Code != want {
			t.Fatalf("/healthz answered %d, want %d", rec.Code, want)
		}

		running = true
	}
}
