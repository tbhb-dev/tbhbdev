// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/database"
)

func TestRoutes(t *testing.T) {
	t.Parallel()

	const version = "1.2.3+test"
	server := httptest.NewServer(newServer(t.Context(), callerTokens{}, api{version: version, db: fakeDatabase{version: "7"}}).Handler)
	t.Cleanup(server.Close)

	for _, test := range []struct {
		path        string
		contentType string
		body        string
	}{
		{"/v1/version", "application/json", `{"version":` + strconv.Quote(version) + "}"},
		{"/healthz", "", ""},
		{"/readyz", "", ""},
	} {
		t.Run(test.path, func(t *testing.T) {
			request, err := http.NewRequestWithContext(t.Context(), http.MethodGet, server.URL+test.path, nil)
			if err != nil {
				t.Fatal(err)
			}

			response, err := server.Client().Do(request)
			if err != nil {
				t.Fatal(err)
			}
			defer response.Body.Close()

			if response.StatusCode != http.StatusOK {
				t.Errorf("status = %d, want %d", response.StatusCode, http.StatusOK)
			}
			if got := response.Header.Get("Content-Type"); got != test.contentType {
				t.Errorf("content type = %q, want %q", got, test.contentType)
			}

			body, err := io.ReadAll(response.Body)
			if err != nil {
				t.Fatal(err)
			}
			if got := strings.TrimSpace(string(body)); got != test.body {
				t.Errorf("body = %q, want %q", got, test.body)
			}
		})
	}
}

type fakeDatabase struct {
	version string
	err     error
}

func (f fakeDatabase) Ping(context.Context) error { return f.err }

func (f fakeDatabase) SchemaVersion(context.Context) (string, error) { return f.version, f.err }

func (fakeDatabase) SaveSession(context.Context, database.NewSession) (string, error) {
	return "", errors.New("unexpected session write")
}

func (fakeDatabase) GetSession(context.Context, string) (database.SessionUser, error) {
	return database.SessionUser{}, errors.New("unexpected session lookup")
}

func (fakeDatabase) RevokeSession(context.Context, string) (string, string, []byte, error) {
	return "", "", nil, errors.New("unexpected session revocation")
}

func TestDatabaseDecidesReadinessAndSchema(t *testing.T) {
	t.Parallel()

	up := api{db: fakeDatabase{version: "7"}}
	if schema, ok := up.GetSchema(t.Context()); !ok || schema.Version != "7" {
		t.Errorf("schema = %+v, %t, want version 7", schema, ok)
	}
	if !up.GetReadiness(t.Context()) {
		t.Error("readiness = false with a database that answers")
	}

	down := api{db: fakeDatabase{err: errors.New("down")}}
	if _, ok := down.GetSchema(t.Context()); ok {
		t.Error("schema ok with a database that fails")
	}
	if down.GetReadiness(t.Context()) {
		t.Error("readiness = true with a database that fails")
	}
}

func TestVersionedPathsRequireCaller(t *testing.T) {
	t.Parallel()

	server := newServer(t.Context(), callerTokens{}, api{version: "dev", db: fakeDatabase{}})
	for _, path := range []string{"/v1", "/v1/", "/v1/tasks", "/v1/version/"} {
		request := httptest.NewRequest(http.MethodGet, path, nil)
		response := httptest.NewRecorder()
		server.Handler.ServeHTTP(response, request)
		if response.Code != http.StatusUnauthorized {
			t.Errorf("%s: status = %d, want %d", path, response.Code, http.StatusUnauthorized)
		}
	}
}

func TestCallerTokenGuardsVersionedRoute(t *testing.T) {
	t.Parallel()

	const local = "test.cli.local-credential"
	const other = "other.worker.other-credential"
	digests := fmt.Sprintf(`{"cli":"%x","worker":"%x"}`, sha256.Sum256([]byte(local)), sha256.Sum256([]byte(other)))
	callers, err := parseCallerTokens("test", digests)
	if err != nil {
		t.Fatal(err)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/tasks", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	handler := callers.guard(mux)

	for _, test := range []struct {
		name   string
		header []string
		want   int
	}{
		{"missing", nil, http.StatusUnauthorized},
		{"valid", []string{"Bearer " + local}, http.StatusOK},
		{"other environment", []string{"Bearer " + other}, http.StatusUnauthorized},
		{"wrong credential", []string{"Bearer test.cli.other-credential"}, http.StatusUnauthorized},
		{"wrong scheme", []string{"Basic " + local}, http.StatusUnauthorized},
		{"duplicate", []string{"Bearer " + local, "Bearer " + local}, http.StatusUnauthorized},
	} {
		t.Run(test.name, func(t *testing.T) {
			request := httptest.NewRequest(http.MethodGet, "/v1/tasks", nil)
			for _, header := range test.header {
				request.Header.Add("Authorization", header)
			}
			response := httptest.NewRecorder()
			handler.ServeHTTP(response, request)
			if response.Code != test.want {
				t.Errorf("status = %d, want %d", response.Code, test.want)
			}
		})
	}
}

func TestServeStopsOnCancellation(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	cancel()

	if err := Serve(ctx, "127.0.0.1:0", "dev", "", "", fakeDatabase{}, SignIn{}); err != nil {
		t.Fatal(err)
	}
}

func TestServeDrainsAnActiveRequest(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	var config net.ListenConfig
	listener, err := config.Listen(ctx, "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
		return
	}
	server := newServer(ctx, callerTokens{}, api{version: "dev", db: fakeDatabase{}})
	draining := make(chan struct{})
	server.RegisterOnShutdown(func() { close(draining) })
	handler := server.Handler
	server.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		cancel()
		<-draining
		handler.ServeHTTP(w, r)
	})
	done := make(chan error, 1)
	go func() { done <- serve(ctx, server, listener) }()

	request, err := http.NewRequestWithContext(t.Context(), http.MethodGet, "http://"+listener.Addr().String()+"/healthz", nil)
	if err != nil {
		t.Fatal(err)
		return
	}
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatal(err)
		return
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		t.Errorf("draining request status = %d, want %d", response.StatusCode, http.StatusOK)
	}
	if err := <-done; err != nil {
		t.Fatal(err)
	}
}
