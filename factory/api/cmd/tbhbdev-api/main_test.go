// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestVersionEndpoint(t *testing.T) {
	t.Parallel()

	server := httptest.NewServer(newHandler())
	t.Cleanup(server.Close)

	status, headers, data := get(t, server, "/v1/version")
	if status != http.StatusOK {
		t.Fatalf("GET /v1/version status = %d, want 200", status)
	}
	if contentType := headers.Get("Content-Type"); contentType != "application/json" {
		t.Errorf("GET /v1/version Content-Type = %q, want application/json", contentType)
	}

	var body struct {
		Version string `json:"version"`
	}
	if err := json.Unmarshal(data, &body); err != nil {
		t.Fatalf("decode version response: %v", err)
	}
	if body.Version != version {
		t.Errorf("GET /v1/version version = %q, want %q", body.Version, version)
	}
}

func TestHealthEndpoints(t *testing.T) {
	t.Parallel()

	server := httptest.NewServer(newHandler())
	t.Cleanup(server.Close)

	for _, path := range []string{"/healthz", "/readyz"} {
		status, _, body := get(t, server, path)
		if status != http.StatusOK {
			t.Errorf("GET %s status = %d, want 200", path, status)
		}
		if len(body) != 0 {
			t.Errorf("GET %s body = %q, want an empty body", path, body)
		}
	}
}

func TestVersionCommand(t *testing.T) {
	t.Parallel()

	var stdout strings.Builder
	err := run(t.Context(), []string{"version"}, &stdout)
	if err != nil {
		t.Fatalf("run version: %v", err)
	}
	if got := stdout.String(); got != version+"\n" {
		t.Errorf("version output = %q, want %q", got, version+"\n")
	}
}

func get(t *testing.T, server *httptest.Server, path string) (int, http.Header, []byte) {
	t.Helper()

	request, err := http.NewRequestWithContext(t.Context(), http.MethodGet, server.URL+path, nil)
	if err != nil {
		t.Fatal(err)
	}
	response, err := server.Client().Do(request)
	if err != nil {
		t.Fatal(err)
		return 0, nil, nil
	}

	defer func() { _ = response.Body.Close() }()

	body, err := io.ReadAll(response.Body)
	if err != nil {
		t.Fatal(err)
	}
	return response.StatusCode, response.Header, body
}
