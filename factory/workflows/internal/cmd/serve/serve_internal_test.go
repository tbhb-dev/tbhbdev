// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package serve

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"testing/fstest"
	"time"
)

var errRefused = errors.New("connection refused")

func TestRegisterRejectsInvalidAdmissionPolicy(t *testing.T) {
	t.Parallel()

	schema := new(fstest.MapFile)
	schema.Data = []byte(`entity Author; entity PullRequest;
		action AdmitPR appliesTo { principal: Author, resource: PullRequest, context: {} };`)

	policy := new(fstest.MapFile)
	policy.Data = []byte(`permit(principal, action == Action::"AdmitPR", resource) when { context.unknown };`)

	files := fstest.MapFS{"admission.cedarschema": schema, "admission.cedar": policy}

	err := Register(
		func(any) { t.Error("registered a workflow with an invalid policy") },
		func(any) { t.Error("registered an activity with an invalid policy") },
		files,
	)
	if err == nil || !strings.Contains(err.Error(), "unknown") {
		t.Fatalf("Register = %v, want a validation error for context.unknown", err)
	}
}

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

// TestStopDuringDialRetriesIsClean cancels the context while the dial retries and expects no error.
func TestStopDuringDialRetriesIsClean(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	time.AfterFunc(200*time.Millisecond, cancel)

	var running atomic.Bool

	var options Options

	options.Address, options.DeploymentName, options.BuildID = "127.0.0.1:1", "factory", "build"

	err := poll(ctx, options, &running, make(chan error))
	if err != nil {
		t.Fatalf("poll after a stop during retries: %v, want nil", err)
	}
}

// TestBareServeAnswersVersionWithoutTemporal runs with no build flags and expects /version to answer.
func TestBareServeAnswersVersionWithoutTemporal(t *testing.T) {
	t.Parallel()

	var lc net.ListenConfig

	probe, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("pick a port: %v", err)

		return
	}

	addr := probe.Addr().String()

	err = probe.Close()
	if err != nil {
		t.Fatalf("release the port: %v", err)
	}

	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan error, 1)

	var options Options

	options.Listen, options.Version = addr, "1.2.3"

	go func() { done <- Run(ctx, options) }()

	var status int

	for range 50 {
		req, reqErr := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+addr+"/version", nil)
		if reqErr != nil {
			t.Fatalf("build request: %v", reqErr)
		}

		resp, doErr := http.DefaultClient.Do(req)
		if doErr == nil {
			status = resp.StatusCode

			_ = resp.Body.Close()

			break
		}

		time.Sleep(50 * time.Millisecond)
	}

	health := 0

	healthReq, reqErr := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+addr+"/healthz", nil)
	if reqErr != nil {
		t.Fatalf("build health request: %v", reqErr)
	}

	healthResp, doErr := http.DefaultClient.Do(healthReq)
	if doErr == nil {
		health = healthResp.StatusCode

		_ = healthResp.Body.Close()
	}

	cancel()

	if status != http.StatusOK {
		t.Fatalf("/version answered %d, want 200", status)
	}

	if health != http.StatusOK {
		t.Fatalf("/healthz answered %d, want 200", health)
	}

	err = <-done
	if err != nil {
		t.Fatalf("Run after cancel: %v, want nil", err)
	}
}
