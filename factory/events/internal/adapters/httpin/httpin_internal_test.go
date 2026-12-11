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
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"testing/iotest"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/intake"
)

const (
	key            = "organization fixture"
	appKey         = "app fixture"
	githubPath     = "/webhooks/github"
	hubSignature   = "X-Hub-Signature-256"
	eventHeader    = "X-Github-Event"
	deliveryHeader = "X-Github-Delivery"
)

func signed(tb testing.TB, secret, body string) *http.Request {
	tb.Helper()

	req := httptest.NewRequestWithContext(tb.Context(), http.MethodPost, githubPath, strings.NewReader(body))
	mac := hmac.New(sha256.New, []byte(secret))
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

func TestGitHubIntake(t *testing.T) {
	t.Parallel()

	var stored envelope.Envelope

	handler := Public(func(_ context.Context, event envelope.Envelope) error {
		stored = event

		return nil
	}, []byte(key), []byte(appKey))

	// Spacing and key order are kept, and either hook's secret signs.
	const raw = `{ "repository":{"full_name":"org/repo"}, "action":"opened" }`

	for _, secret := range []string{key, appKey} {
		status(t, handler, signed(t, secret, raw), http.StatusAccepted)

		if string(stored.Payload) != raw || stored.Subject() != "events.github.pull_request" {
			t.Fatalf("unexpected GitHub envelope: %+v", stored)
		}
	}

	// A ping and a future event name publish too.
	for _, name := range []string{"ping", "future_event"} {
		req := signed(t, key, "{}")
		req.Header.Set(eventHeader, name)
		status(t, handler, req, http.StatusAccepted)

		if stored.Subject() != "events.github."+name {
			t.Fatalf("subject %q for %s", stored.Subject(), name)
		}
	}

	// A 25 MB body publishes byte for byte; one past the budget does not.
	large := strings.Repeat("x", 25_000_000)
	status(t, handler, signed(t, appKey, large), http.StatusAccepted)

	if string(stored.Payload) != large {
		t.Fatal("25 MB body changed")
	}
}

func TestGitHubRejections(t *testing.T) {
	t.Parallel()

	store := func(_ context.Context, event envelope.Envelope) error {
		t.Errorf("unexpected write for %s", event.Provider)

		return nil
	}
	handler := Public(store, []byte(key), []byte(appKey))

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
	} {
		req := signed(t, key, test.body)
		if test.header != "" {
			req.Header.Set(test.header, test.value)
		}

		status(t, handler, req, test.want)
	}

	status(t, handler, signed(t, "another secret", "{}"), http.StatusUnauthorized)

	broken := signed(t, key, "{}")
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

	for _, secrets := range [][2]string{{" ", appKey}, {key, ""}, {key, key}} {
		status(t, Public(store, []byte(secrets[0]), []byte(secrets[1])), signed(t, key, "{}"), http.StatusNotFound)
	}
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
		store := func(context.Context, envelope.Envelope) error { return test.err }
		handler := Public(store, []byte(key), []byte(appKey))
		status(t, handler, signed(t, key, "{}"), test.want)
	}
}

func FuzzGitHubUnsigned(f *testing.F) {
	f.Add(`{"action":"opened"}`, "")
	f.Add(`{"action":"closed"}`, "sha256=00")
	f.Fuzz(func(t *testing.T, body, signature string) {
		req := signed(t, key, body)
		if strings.EqualFold(req.Header.Get(hubSignature), signature) {
			return
		}

		req.Header.Set(hubSignature, signature)

		handler := Public(func(context.Context, envelope.Envelope) error {
			t.Fatal("stored a body without a valid signature")

			return nil
		}, []byte(key), []byte(appKey))
		handler.ServeHTTP(httptest.NewRecorder(), req)
	})
}
