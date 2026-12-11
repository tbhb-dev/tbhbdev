// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestVersion(t *testing.T) {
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
			handler(upstream.URL).ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/version", nil))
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
	handler("http://127.0.0.1:0").ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/api/v1/me", nil))
	if rec.Code != http.StatusUnauthorized {
		t.Errorf("status = %d, want 401", rec.Code)
	}
}
