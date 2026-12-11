// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"testing/iotest"

	"go.tbhb.dev/tbhbdev/factory/support/repofilter"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/intake"
)

const (
	key            = "webhook fixture"
	githubPath     = "/webhooks/github"
	hubSignature   = "X-Hub-Signature-256"
	eventHeader    = "X-Github-Event"
	deliveryHeader = "X-Github-Delivery"
)

func signed(tb testing.TB, body string) *http.Request {
	tb.Helper()

	req := httptest.NewRequestWithContext(tb.Context(), http.MethodPost, githubPath, strings.NewReader(body))
	mac := hmac.New(sha256.New, []byte(key))
	_, _ = mac.Write([]byte(body))

	req.Header.Set(hubSignature, "sha256="+hex.EncodeToString(mac.Sum(nil)))
	req.Header.Set(eventHeader, "pull_request")
	req.Header.Set(deliveryHeader, "delivery-1")

	return req
}

func status(t *testing.T, handler http.Handler, req *http.Request, want int) {
	t.Helper()

	response := httptest.NewRecorder()
	handler.ServeHTTP(response, req)

	if response.Code != want {
		t.Fatalf("%s: status %d, want %d", req.URL.Path, response.Code, want)
	}
}

func githubIntake(tb testing.TB, patterns string, store intake.Store, logs io.Writer) intake.GitHub {
	tb.Helper()

	repositories, err := repofilter.Parse(patterns)
	if err != nil {
		tb.Fatalf("parse repository patterns: %v", err)
	}

	return intake.GitHub{Store: store, Logger: slog.New(slog.NewTextHandler(logs, nil)), Repositories: repositories}
}

func TestGitHubIntake(t *testing.T) {
	t.Parallel()

	var stored envelope.Envelope

	github := githubIntake(t, "org/repo", func(_ context.Context, event envelope.Envelope) error {
		stored = event

		return nil
	}, io.Discard)
	handler := Public(github, []byte(key))

	// Spacing and key order are kept.
	const raw = `{ "repository":{"full_name":"org/repo"}, "action":"opened" }`

	status(t, handler, signed(t, raw), http.StatusAccepted)

	if string(stored.Payload) != raw || stored.Subject() != "events.github.pull_request" {
		t.Fatalf("unexpected GitHub envelope: %+v", stored)
	}

	// A ping and a future event name publish too.
	for _, name := range []string{"ping", "future_event"} {
		req := signed(t, "{}")
		req.Header.Set(eventHeader, name)
		status(t, handler, req, http.StatusAccepted)

		if stored.Subject() != "events.github."+name {
			t.Fatalf("subject %q for %s", stored.Subject(), name)
		}
	}

	// A 25 MB body publishes byte for byte; one past the budget does not.
	const (
		prefix = `{"repository":{"full_name":"org/repo"},"padding":"`
		suffix = `"}`
	)

	large := prefix + strings.Repeat("x", 25_000_000-len(prefix)-len(suffix)) + suffix
	status(t, handler, signed(t, large), http.StatusAccepted)

	if string(stored.Payload) != large {
		t.Fatal("25 MB body changed")
	}
}

func TestGitHubRepositoryFiltering(t *testing.T) {
	t.Parallel()

	const (
		exact = "tbhb-dev/repo-a,tbhb-dev/repo-b"
		glob  = "tbhb-dev/*,!tbhb-dev/*-spike"
	)

	for _, test := range []struct {
		patterns   string
		repository string
		wantStore  bool
	}{
		{exact, "tbhb-dev/repo-a", true},
		{exact, "tbhb-dev/repo-b", true},
		{exact, "TBHB-DEV/Repo-B", true},
		{exact, "tbhb-dev/repo-c", false},
		{glob, "tbhb-dev/repo-c", true},
		{glob, "tbhb-dev/repo-spike", false},
		{glob, "another-org/repo-c", false},
		{"!tbhb-dev/*-spike,tbhb-dev/*", "tbhb-dev/repo-spike", false},
		{exact, "", true},
	} {
		var logs strings.Builder

		stored := false
		github := githubIntake(t, test.patterns, func(context.Context, envelope.Envelope) error {
			stored = true

			return nil
		}, &logs)
		body := `{"organization":{"login":"tbhb-dev"}}`

		if test.repository != "" {
			body = `{"repository":{"full_name":"` + test.repository + `"}}`
		}

		status(t, Public(github, []byte(key)), signed(t, body), http.StatusAccepted)

		if stored != test.wantStore {
			t.Errorf("%q with patterns %q: stored %v, want %v", test.repository, test.patterns, stored, test.wantStore)
		}

		logged := strings.Contains(logs.String(), "repository="+test.repository)
		if logged == test.wantStore {
			t.Errorf("%q with patterns %q: unexpected drop log %q", test.repository, test.patterns, logs.String())
		}
	}
}

func TestGitHubRejections(t *testing.T) {
	t.Parallel()

	store := func(_ context.Context, event envelope.Envelope) error {
		t.Errorf("unexpected write for %s", event.Provider)

		return nil
	}
	github := githubIntake(t, "org/repo", store, io.Discard)
	handler := Public(github, []byte(key))

	for _, test := range []struct {
		body   string
		header string
		value  string
		want   int
	}{
		{"{", hubSignature, "", http.StatusUnauthorized},
		{"{}", hubSignature, "sha256=00", http.StatusUnauthorized},
		{"{}", hubSignature, "sha256=" + strings.Repeat("g", 64), http.StatusUnauthorized},
		{"{", hubSignature, "sha256=" + strings.Repeat("0", 64), http.StatusUnauthorized},
		{"{}", eventHeader, "issue.>", http.StatusBadRequest},
		{"{}", eventHeader, "Issues", http.StatusBadRequest},
		{"{}", deliveryHeader, "", http.StatusBadRequest},
		{"", "", "", http.StatusBadRequest},
		{"{", "", "", http.StatusBadRequest},
		{`{"repository":{}}`, "", "", http.StatusAccepted},
	} {
		req := signed(t, test.body)
		if test.header != "" {
			req.Header.Set(test.header, test.value)
		}

		status(t, handler, req, test.want)
	}

	broken := signed(t, "{}")
	broken.Body = io.NopCloser(iotest.ErrReader(io.ErrUnexpectedEOF))
	status(t, handler, broken, http.StatusBadRequest)

	oversize := httptest.NewRequestWithContext(t.Context(), http.MethodPost, githubPath, nil)
	oversize.ContentLength = envelope.MaxBody + 1
	status(t, handler, oversize, http.StatusRequestEntityTooLarge)

	oversize.ContentLength = -1
	oversize.Body = io.NopCloser(strings.NewReader(strings.Repeat("x", envelope.MaxBody+1)))
	status(t, handler, oversize, http.StatusRequestEntityTooLarge)

	get := httptest.NewRequestWithContext(t.Context(), http.MethodGet, githubPath, nil)
	status(t, handler, get, http.StatusNotFound)
	other := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/webhooks/grafana", nil)
	status(t, handler, other, http.StatusNotFound)
	status(t, Public(github, []byte(" ")), signed(t, "{}"), http.StatusNotFound)
}

func TestGitHubStoreStatus(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		err  error
		want int
	}{
		{intake.ErrBodyConflict, http.StatusConflict},
		{intake.ErrStoreLimit, http.StatusRequestEntityTooLarge},
		{errors.ErrUnsupported, http.StatusServiceUnavailable},
	} {
		github := githubIntake(t, "org/repo", func(context.Context, envelope.Envelope) error {
			return test.err
		}, io.Discard)
		status(t, Public(github, []byte(key)), signed(t, "{}"), test.want)
	}
}

func FuzzGitHubUnsigned(f *testing.F) {
	f.Add(`{"action":"opened"}`, "")
	f.Add(`{"action":"closed"}`, "sha256=00")
	f.Fuzz(func(t *testing.T, body, signature string) {
		req := signed(t, body)
		if strings.EqualFold(req.Header.Get(hubSignature), signature) {
			return
		}

		req.Header.Set(hubSignature, signature)

		github := githubIntake(t, "org/repo", func(context.Context, envelope.Envelope) error {
			t.Fatal("stored a body without a valid signature")

			return nil
		}, io.Discard)
		Public(github, []byte(key)).ServeHTTP(httptest.NewRecorder(), req)
	})
}
