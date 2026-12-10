// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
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

func TestGitHubIntake(t *testing.T) {
	t.Parallel()

	const raw = `{ "repository":{"full_name":"org/repo"}, "action":"opened",` +
		`"pull_request":{"number":7,"head":{"sha":"abc"}} }`

	var stored envelope.Envelope

	handler := Public(func(_ context.Context, event envelope.Envelope) error {
		stored = event

		return nil
	}, []byte(key))
	status(t, handler, signed(t, raw), http.StatusAccepted)

	if string(stored.Payload) != raw || stored.Projected != nil || stored.Repository == nil ||
		*stored.Repository != "org/repo" || stored.Subject() != "events.github.pull_request" {
		t.Fatalf("unexpected GitHub envelope: %+v", stored)
	}

	const prefix = `{"action":"labeled","after":"abc",` +
		`"check_run":{"name":"test","conclusion":"success","head_sha":"abc","extra":true},` +
		`"check_suite":{"conclusion":"failure","head_sha":"abc"},"workflow_job":{"name":"test","head_sha":"abc"},` +
		`"workflow_run":{"path":"workflow.yml","head_sha":"abc"},"sender":{"login":"sam"},` +
		`"issue":{"number":7,"labels":[{"name":"fix"}]},"label":{"name":"fix"},` +
		`"pull_request":{"number":7,"head":{"sha":"abc"}},"padding":"`

	const suffix = `"}`

	const bodyCap = 960 << 10

	boundary := prefix + strings.Repeat("x", bodyCap-len(prefix)-len(suffix)) + suffix
	status(t, handler, signed(t, boundary), http.StatusAccepted)

	if stored.Projected != nil || string(stored.Payload) != boundary {
		t.Fatal("body at the projection threshold changed")
	}

	large := boundary + " "
	status(t, handler, signed(t, large), http.StatusAccepted)

	var fields map[string]json.RawMessage

	err := json.Unmarshal(stored.Projected, &fields)
	if err != nil {
		t.Fatal(err)
	}

	want := map[string]string{
		"action": `"labeled"`, "after": `"abc"`, "truncated": "true",
		"check_run":   `{"name":"test","conclusion":"success","head_sha":"abc"}`,
		"check_suite": `{"conclusion":"failure","head_sha":"abc"}`, "workflow_job": `{"name":"test","head_sha":"abc"}`,
		"workflow_run": `{"path":"workflow.yml","head_sha":"abc"}`, "sender": `{"login":"sam"}`,
		"issue": `{"number":7,"labels":[{"name":"fix"}]}`, "label": `{"name":"fix"}`,
		"pull_request": `{"head":{"sha":"abc"},"number":7}`,
	}
	if len(fields) != len(want) || string(stored.Payload) != large {
		t.Fatal("projection retained extra fields or changed signed bytes")
	}

	for name, value := range want {
		if string(fields[name]) != value {
			t.Errorf("projected %s = %s, want %s", name, fields[name], value)
		}
	}

	invalid := strings.Replace(large, `"number":7`, `"number":"7"`, 1)
	status(t, handler, signed(t, invalid), http.StatusBadRequest)
}

func TestGitHubRejections(t *testing.T) {
	t.Parallel()

	store := func(_ context.Context, event envelope.Envelope) error {
		t.Errorf("unexpected write for %s", event.Provider)

		return nil
	}
	handler := Public(store, []byte(key))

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
		{"{}", eventHeader, "ping", http.StatusAccepted},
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

	declared := signed(t, "{}")
	declared.ContentLength = (6 << 20) + 1
	declared.Header.Del(hubSignature)
	status(t, handler, declared, http.StatusRequestEntityTooLarge)

	huge := signed(t, strings.Repeat("x", (6<<20)+1))
	huge.ContentLength = -1
	huge.Header.Del(hubSignature)
	status(t, handler, huge, http.StatusRequestEntityTooLarge)

	get := httptest.NewRequestWithContext(t.Context(), http.MethodGet, githubPath, nil)
	status(t, handler, get, http.StatusNotFound)
	other := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/webhooks/grafana", nil)
	status(t, handler, other, http.StatusNotFound)
	status(t, Public(store, []byte(" ")), signed(t, "{}"), http.StatusNotFound)
}

func TestGitHubStoreStatus(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		err  error
		want int
	}{
		{nil, http.StatusAccepted},
		{intake.ErrBodyConflict, http.StatusConflict},
		{intake.ErrStoreLimit, http.StatusRequestEntityTooLarge},
		{errors.ErrUnsupported, http.StatusServiceUnavailable},
	} {
		handler := Public(func(context.Context, envelope.Envelope) error { return test.err }, []byte(key))
		status(t, handler, signed(t, "{}"), test.want)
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

		handler := Public(func(context.Context, envelope.Envelope) error {
			t.Fatal("stored a body without a valid signature")

			return nil
		}, []byte(key))
		handler.ServeHTTP(httptest.NewRecorder(), req)
	})
}
