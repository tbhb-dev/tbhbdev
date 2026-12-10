// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"context"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
)

func TestRoutesWithoutDatabase(t *testing.T) {
	t.Parallel()

	const version = "1.2.3+test"
	server := httptest.NewServer(newServer(t.Context(), version).Handler)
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

func TestServeStopsOnCancellation(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	cancel()

	if err := Serve(ctx, "127.0.0.1:0", "dev"); err != nil {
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
	server := newServer(ctx, "dev")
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
