// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
)

func TestVersion(t *testing.T) {
	const buildVersion = "1.2.3"
	original := version
	t.Cleanup(func() { version = original })
	version = buildVersion

	for _, tc := range []struct {
		name           string
		ios            bool
		path           string
		upstreamStatus int
		body           string
		wantStatus     int
	}{
		{"web both versions", false, "/api/v1/version", http.StatusOK, `{"version":"api-build"}`, http.StatusOK},
		{"web upstream unavailable", false, "/api/v1/version", http.StatusServiceUnavailable, `{"version":"api-build"}`, http.StatusBadGateway},
		{"web empty upstream version", false, "/api/v1/version", http.StatusOK, `{"version":""}`, http.StatusBadGateway},
		{"ios both versions", true, "/bff/ios/v1/version", http.StatusOK, `{"version":"api-build"}`, http.StatusOK},
		{"ios upstream unavailable", true, "/bff/ios/v1/version", http.StatusServiceUnavailable, `{"version":"api-build"}`, http.StatusBadGateway},
		{"ios empty upstream version", true, "/bff/ios/v1/version", http.StatusOK, `{"version":""}`, http.StatusBadGateway},
	} {
		t.Run(tc.name, func(t *testing.T) {
			upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodGet || r.URL.Path != "/v1/version" {
					t.Errorf("upstream request = %s %s, want GET /v1/version", r.Method, r.URL.Path)
				}
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(tc.upstreamStatus)
				fmt.Fprint(w, tc.body)
			}))
			defer upstream.Close()

			cfg := testConfig(t, upstream.URL)
			h := handler(t.Context(), cfg)
			if tc.ios {
				h = appleHandler(t.Context(), cfg, tc.path)
			}
			rec := httptest.NewRecorder()
			h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, tc.path, nil))
			if rec.Code != tc.wantStatus {
				t.Fatalf("status = %d, want %d", rec.Code, tc.wantStatus)
			}
			if tc.wantStatus == http.StatusOK {
				var got struct {
					Version    string `json:"version"`
					APIVersion string `json:"apiVersion"`
				}
				if err := json.NewDecoder(rec.Body).Decode(&got); err != nil {
					t.Fatal(err)
				}
				if got.Version != buildVersion || got.APIVersion != "api-build" {
					t.Errorf("versions = %+v, want %q and api-build", got, buildVersion)
				}
			}
		})
	}

	ios := appleHandler(t.Context(), testConfig(t, "http://127.0.0.1:0"), "/bff/ios/v1/version")
	for _, path := range []string{"/api/v1/version", "/bff/macos/v1/version", "/api/v1/me", "/auth/login/github"} {
		if rec := do(ios, http.MethodGet, path, ""); rec.Code != http.StatusNotFound {
			t.Errorf("GET %s = %d, want 404", path, rec.Code)
		}
	}
}

func TestMacOSVersion(t *testing.T) {
	const buildVersion = "1.2.3"
	original := version
	t.Cleanup(func() { version = original })
	version = buildVersion

	for _, tc := range []struct {
		name           string
		upstreamStatus int
		body           string
		wantStatus     int
	}{
		{"both versions", http.StatusOK, `{"version":"api-build"}`, http.StatusOK},
		{"upstream unavailable", http.StatusServiceUnavailable, `{"version":"api-build"}`, http.StatusBadGateway},
		{"empty upstream version", http.StatusOK, `{"version":""}`, http.StatusBadGateway},
		{"invalid upstream json", http.StatusOK, "not-json", http.StatusBadGateway},
	} {
		t.Run(tc.name, func(t *testing.T) {
			upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodGet || r.URL.Path != "/v1/version" {
					t.Errorf("upstream request = %s %s, want GET /v1/version", r.Method, r.URL.Path)
				}
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(tc.upstreamStatus)
				fmt.Fprint(w, tc.body)
			}))
			defer upstream.Close()

			rec := httptest.NewRecorder()
			appleHandler(t.Context(), testConfig(t, upstream.URL), "/bff/macos/v1/version").ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/bff/macos/v1/version", nil))
			if rec.Code != tc.wantStatus {
				t.Fatalf("status = %d, want %d", rec.Code, tc.wantStatus)
			}
			if tc.wantStatus == http.StatusOK {
				if got := rec.Header().Get("Content-Type"); got != "application/json" {
					t.Errorf("Content-Type = %q, want application/json", got)
				}
				var got struct {
					Version    string `json:"version"`
					APIVersion string `json:"apiVersion"`
				}
				if err := json.NewDecoder(rec.Body).Decode(&got); err != nil {
					t.Fatal(err)
				}
				if got.Version != buildVersion || got.APIVersion != "api-build" {
					t.Errorf("versions = %+v, want %q and api-build", got, buildVersion)
				}
			}
		})
	}

	h := appleHandler(t.Context(), testConfig(t, "http://127.0.0.1:0"), "/bff/macos/v1/version")
	for _, path := range []string{"/api/v1/version", "/bff/ios/v1/version", "/api/v1/me", "/auth/login/github"} {
		if rec := do(h, http.MethodGet, path, ""); rec.Code != http.StatusNotFound {
			t.Errorf("GET %s = %d, want 404", path, rec.Code)
		}
	}
}

func TestMeRequiresSession(t *testing.T) {
	rec := httptest.NewRecorder()
	handler(t.Context(), testConfig(t, "http://127.0.0.1:0")).ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/me", nil))
	if rec.Code != http.StatusUnauthorized {
		t.Errorf("status = %d, want 401", rec.Code)
	}
	if got := rec.Header().Get("Cache-Control"); got != "no-store" {
		t.Errorf("Cache-Control = %q, want no-store", got)
	}
}

func TestWebRejectsWrongMethods(t *testing.T) {
	h := handler(t.Context(), testConfig(t, "http://127.0.0.1:0"))
	for _, tc := range []struct {
		method, path, allow string
		private             bool
	}{
		{http.MethodPost, "/api/v1/version", "GET, HEAD", false},
		{http.MethodPost, "/api/v1/me", "GET, HEAD", true},
		{http.MethodPost, "/auth/login/github", "GET, HEAD", true},
		{http.MethodPost, "/auth/callback/github", "GET, HEAD", true},
		{http.MethodGet, "/auth/logout", "POST", true},
	} {
		rec := do(h, tc.method, tc.path, "")
		if rec.Code != http.StatusMethodNotAllowed || rec.Header().Get("Allow") != tc.allow {
			t.Errorf("%s %s = %d with Allow %q, want 405 with %q", tc.method, tc.path, rec.Code, rec.Header().Get("Allow"), tc.allow)
		}
		if got := rec.Header().Get("Cache-Control"); tc.private && got != "no-store" {
			t.Errorf("%s %s Cache-Control = %q, want no-store", tc.method, tc.path, got)
		}
	}
}

func TestWebRejectsChunkedBody(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("unexpected upstream request to %s", r.URL.Path)
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer upstream.Close()
	server := httptest.NewServer(handler(t.Context(), testConfig(t, upstream.URL)))
	defer server.Close()
	client := server.Client()
	client.CheckRedirect = func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse }

	for _, tc := range []struct {
		method, path string
		private      bool
	}{
		{http.MethodGet, "/api/v1/version", false},
		{http.MethodGet, "/api/v1/me", true},
		{http.MethodGet, "/auth/login/github", true},
		{http.MethodGet, "/auth/callback/github", true},
		{http.MethodPost, "/auth/logout", true},
	} {
		t.Run(tc.path, func(t *testing.T) {
			req, err := http.NewRequestWithContext(t.Context(), tc.method, server.URL+tc.path, strings.NewReader("unexpected body"))
			if err != nil {
				t.Fatal(err)
			}
			req.ContentLength = -1 // An HTTP/1.1 body with unknown length uses chunked encoding.
			req.Header.Set("Origin", webOrigin)
			resp, err := client.Do(req)
			if err != nil {
				t.Fatal(err)
			}
			defer resp.Body.Close()
			if resp.StatusCode != http.StatusRequestEntityTooLarge {
				t.Errorf("status = %d, want 413", resp.StatusCode)
			}
			if got := resp.Header.Get("Cache-Control"); tc.private && got != "no-store" {
				t.Errorf("Cache-Control = %q, want no-store", got)
			}
		})
	}
}

func TestProbes(t *testing.T) {
	for _, target := range []struct {
		name  string
		build func(context.Context, Config) http.Handler
	}{
		{"web", handler},
		{"ios", func(ctx context.Context, cfg Config) http.Handler {
			return appleHandler(ctx, cfg, "/bff/ios/v1/version")
		}},
		{"macos", func(ctx context.Context, cfg Config) http.Handler {
			return appleHandler(ctx, cfg, "/bff/macos/v1/version")
		}},
	} {
		t.Run(target.name, func(t *testing.T) {
			var upstreamStatus atomic.Int32
			var rejectUpstream atomic.Bool
			upstreamStatus.Store(http.StatusOK)
			upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if rejectUpstream.Load() {
					t.Errorf("unexpected upstream request to %s", r.URL.Path)
					w.WriteHeader(http.StatusInternalServerError)
					return
				}
				if r.Method != http.MethodGet || r.URL.Path != "/readyz" {
					t.Errorf("upstream request = %s %s, want GET /readyz", r.Method, r.URL.Path)
				}
				w.WriteHeader(int(upstreamStatus.Load()))
			}))
			defer upstream.Close()

			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			h := target.build(ctx, testConfig(t, upstream.URL))

			for _, tc := range []struct {
				path string
				want int
			}{
				{"/healthz", http.StatusOK},
				{"/readyz", http.StatusOK},
			} {
				rec := httptest.NewRecorder()
				h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, tc.path, nil))
				if rec.Code != tc.want {
					t.Errorf("GET %s = %d, want %d", tc.path, rec.Code, tc.want)
				}
			}

			upstreamStatus.Store(http.StatusServiceUnavailable)
			for _, tc := range []struct {
				path string
				want int
			}{
				{"/healthz", http.StatusOK},
				{"/readyz", http.StatusServiceUnavailable},
			} {
				rec := httptest.NewRecorder()
				h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, tc.path, nil))
				if rec.Code != tc.want {
					t.Errorf("GET %s with upstream 503 = %d, want %d", tc.path, rec.Code, tc.want)
				}
			}
			upstreamStatus.Store(http.StatusOK)

			for _, path := range []string{"/healthz", "/readyz"} {
				rec := do(h, http.MethodPost, path, "")
				if rec.Code != http.StatusMethodNotAllowed || rec.Header().Get("Allow") != "GET, HEAD" {
					t.Errorf("POST %s = %d with Allow %q, want 405 with GET, HEAD", path, rec.Code, rec.Header().Get("Allow"))
				}
			}

			rejectUpstream.Store(true)
			server := httptest.NewServer(h)
			defer server.Close()
			for _, path := range []string{"/healthz", "/readyz"} {
				req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, server.URL+path, strings.NewReader("unexpected body"))
				if err != nil {
					t.Fatal(err)
				}
				req.ContentLength = -1 // An HTTP/1.1 body with unknown length uses chunked encoding.
				resp, err := server.Client().Do(req)
				if err != nil {
					t.Fatal(err)
				}
				resp.Body.Close()
				if resp.StatusCode != http.StatusRequestEntityTooLarge {
					t.Errorf("GET %s with chunked body = %d, want 413", path, resp.StatusCode)
				}
			}
			rejectUpstream.Store(false)

			cancel()
			rec := httptest.NewRecorder()
			h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/readyz", nil))
			if rec.Code != http.StatusServiceUnavailable {
				t.Errorf("readiness after cancellation = %d, want 503", rec.Code)
			}
		})
	}
}

func TestAppleRejectsWrongMethodsAndChunkedBody(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("unexpected upstream request to %s", r.URL.Path)
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer upstream.Close()

	cases := []struct {
		name string
		path string
		h    http.Handler
	}{
		{"ios", "/bff/ios/v1/version", appleHandler(t.Context(), testConfig(t, upstream.URL), "/bff/ios/v1/version")},
		{"macos", "/bff/macos/v1/version", appleHandler(t.Context(), testConfig(t, upstream.URL), "/bff/macos/v1/version")},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			rec := do(tc.h, http.MethodPost, tc.path, "")
			if rec.Code != http.StatusMethodNotAllowed || rec.Header().Get("Allow") != "GET, HEAD" {
				t.Errorf("POST %s = %d with Allow %q, want 405 with GET, HEAD", tc.path, rec.Code, rec.Header().Get("Allow"))
			}

			server := httptest.NewServer(tc.h)
			defer server.Close()
			req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, server.URL+tc.path, strings.NewReader("unexpected body"))
			if err != nil {
				t.Fatal(err)
			}
			req.ContentLength = -1 // An HTTP/1.1 body with unknown length uses chunked encoding.
			resp, err := server.Client().Do(req)
			if err != nil {
				t.Fatal(err)
			}
			defer resp.Body.Close()
			if resp.StatusCode != http.StatusRequestEntityTooLarge {
				t.Errorf("GET %s with chunked body status = %d, want 413", tc.path, resp.StatusCode)
			}
		})
	}
}
