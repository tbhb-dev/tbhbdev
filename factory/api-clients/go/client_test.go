// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package apiclient

import (
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
)

func newTestClient(t *testing.T, handler http.HandlerFunc) *ClientWithResponses {
	t.Helper()

	server := httptest.NewServer(handler)
	t.Cleanup(server.Close)

	client, err := NewClientWithResponses(server.URL)
	if err != nil || client == nil {
		t.Fatalf("NewClientWithResponses: err=%v, client=%v", err, client)
		panic("unreachable")
	}
	return client
}

func TestGetVersion(t *testing.T) {
	t.Parallel()

	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/v1/version" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"version":"dev"}`)
	})

	response, err := client.GetVersionWithResponse(t.Context())
	if err != nil {
		t.Fatal(err)
		return
	}
	if response.JSON200 == nil || response.JSON200.Version != "dev" {
		t.Fatalf("GetVersion response = %+v, want version dev", response)
	}
}

func TestGetSchema(t *testing.T) {
	t.Parallel()

	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/v1/schema" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"version":"7"}`)
	})

	response, err := client.GetSchemaWithResponse(t.Context())
	if err != nil {
		t.Fatal(err)
		return
	}
	if response.StatusCode() != http.StatusOK || response.JSON200 == nil || response.JSON200.Version != "7" {
		t.Fatalf("GetSchema response = %+v, want 200 with version 7", response)
	}

	unready := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/v1/schema" {
			http.NotFound(w, r)
			return
		}
		w.WriteHeader(http.StatusServiceUnavailable)
	})

	unreadyResp, err := unready.GetSchemaWithResponse(t.Context())
	if err != nil {
		t.Fatal(err)
		return
	}
	if unreadyResp.StatusCode() != http.StatusServiceUnavailable || unreadyResp.JSON200 != nil {
		t.Fatalf("GetSchema unready response = %+v, want 503 with nil JSON200", unreadyResp)
	}
}

func TestGetHealth(t *testing.T) {
	t.Parallel()

	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/healthz" {
			http.NotFound(w, r)
			return
		}
		w.WriteHeader(http.StatusOK)
	})

	response, err := client.GetHealthWithResponse(t.Context())
	if err != nil {
		t.Fatal(err)
		return
	}
	if response.StatusCode() != http.StatusOK {
		t.Fatalf("GetHealth status = %d, want 200", response.StatusCode())
	}
}

func TestGetReadiness(t *testing.T) {
	t.Parallel()

	ready := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/readyz" {
			http.NotFound(w, r)
			return
		}
		w.WriteHeader(http.StatusOK)
	})

	readyResp, err := ready.GetReadinessWithResponse(t.Context())
	if err != nil {
		t.Fatal(err)
		return
	}
	if readyResp.StatusCode() != http.StatusOK {
		t.Fatalf("GetReadiness ready status = %d, want 200", readyResp.StatusCode())
	}

	unready := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/readyz" {
			http.NotFound(w, r)
			return
		}
		w.WriteHeader(http.StatusServiceUnavailable)
	})

	unreadyResp, err := unready.GetReadinessWithResponse(t.Context())
	if err != nil {
		t.Fatal(err)
		return
	}
	if unreadyResp.StatusCode() != http.StatusServiceUnavailable {
		t.Fatalf("GetReadiness unready status = %d, want 503", unreadyResp.StatusCode())
	}
}
