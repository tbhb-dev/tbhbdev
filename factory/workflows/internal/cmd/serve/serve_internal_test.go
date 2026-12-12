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

	sdk "go.temporal.io/sdk/client"
)

var errRefused = errors.New("connection refused")

// TestConnectRetriesAfterAFailedDial fails the first dial and expects a second attempt to succeed.
func TestConnectRetriesAfterAFailedDial(t *testing.T) {
	t.Parallel()

	calls := 0

	dial := func(context.Context, sdk.Options) (sdk.Client, error) {
		calls++
		if calls == 1 {
			return nil, errRefused
		}

		return nil, nil //nolint:nilnil // The test needs no client, only the attempt count.
	}

	var options sdk.Options

	_, err := connect(t.Context(), dial, options, time.Millisecond)
	if err != nil || calls != 2 {
		t.Fatalf("connect: error %v after %d dials, want nil after 2", err, calls)
	}
}

// TestConnectGivesUp returns the last dial error once the attempts run out.
func TestConnectGivesUp(t *testing.T) {
	t.Parallel()

	dial := func(context.Context, sdk.Options) (sdk.Client, error) { return nil, errRefused }

	var options sdk.Options

	_, err := connect(t.Context(), dial, options, time.Millisecond)
	if !errors.Is(err, errRefused) {
		t.Fatalf("connect: error %v, want %v", err, errRefused)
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
