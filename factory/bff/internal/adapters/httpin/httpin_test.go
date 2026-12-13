// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestVersion(t *testing.T) {
	for _, tc := range []struct {
		name           string
		ios            bool
		path           string
		upstreamStatus int
		wantStatus     int
	}{
		{"web both versions", false, "/api/v1/version", http.StatusOK, http.StatusOK},
		{"web upstream unavailable", false, "/api/v1/version", http.StatusServiceUnavailable, http.StatusBadGateway},
		{"ios both versions", true, "/bff/ios/v1/version", http.StatusOK, http.StatusOK},
		{"ios upstream unavailable", true, "/bff/ios/v1/version", http.StatusServiceUnavailable, http.StatusBadGateway},
	} {
		t.Run(tc.name, func(t *testing.T) {
			upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodGet || r.URL.Path != "/v1/version" {
					t.Errorf("upstream request = %s %s, want GET /v1/version", r.Method, r.URL.Path)
				}
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(tc.upstreamStatus)
				fmt.Fprint(w, `{"version":"api-build"}`)
			}))
			defer upstream.Close()

			cfg := testConfig(t, upstream.URL)
			cfg.IOS = tc.ios
			rec := httptest.NewRecorder()
			handler(t.Context(), cfg).ServeHTTP(rec, httptest.NewRequest(http.MethodGet, tc.path, nil))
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
				if got.Version != version || got.APIVersion != "api-build" {
					t.Errorf("versions = %+v, want %q and api-build", got, version)
				}
			}
		})
	}
}

func TestMacOSVersion(t *testing.T) {
	for _, tc := range []struct {
		name           string
		upstreamStatus int
		wantStatus     int
	}{
		{"both versions", http.StatusOK, http.StatusOK},
		{"upstream unavailable", http.StatusServiceUnavailable, http.StatusBadGateway},
	} {
		t.Run(tc.name, func(t *testing.T) {
			upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodGet || r.URL.Path != "/v1/version" {
					t.Errorf("upstream request = %s %s, want GET /v1/version", r.Method, r.URL.Path)
				}
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(tc.upstreamStatus)
				fmt.Fprint(w, `{"version":"api-build"}`)
			}))
			defer upstream.Close()

			rec := httptest.NewRecorder()
			macosHandler(t.Context(), testConfig(t, upstream.URL)).ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/bff/macos/v1/version", nil))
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
				if got.Version != version || got.APIVersion != "api-build" {
					t.Errorf("versions = %+v, want %q and api-build", got, version)
				}
			}
		})
	}
}

func TestMeRequiresSession(t *testing.T) {
	rec := httptest.NewRecorder()
	handler(t.Context(), testConfig(t, "http://127.0.0.1:0")).ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/me", nil))
	if rec.Code != http.StatusUnauthorized {
		t.Errorf("status = %d, want 401", rec.Code)
	}
}

func TestProbes(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/readyz" {
			t.Errorf("upstream request = %s %s, want GET /readyz", r.Method, r.URL.Path)
		}
		w.WriteHeader(http.StatusOK)
	}))
	defer upstream.Close()

	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	handler := handler(ctx, testConfig(t, upstream.URL))
	for _, tc := range []struct {
		path string
		want int
	}{
		{"/healthz", http.StatusOK},
		{"/readyz", http.StatusOK},
	} {
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, tc.path, nil))
		if rec.Code != tc.want {
			t.Errorf("GET %s = %d, want %d", tc.path, rec.Code, tc.want)
		}
	}

	cancel()
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/readyz", nil))
	if rec.Code != http.StatusServiceUnavailable {
		t.Errorf("readiness after cancellation = %d, want 503", rec.Code)
	}
}
