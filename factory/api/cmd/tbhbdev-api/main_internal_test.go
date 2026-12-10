// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
)

func TestRoutesWithoutDatabase(t *testing.T) {
	t.Parallel()

	server := httptest.NewServer(newServer(t.Context()).Handler)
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

func TestVersionCommand(t *testing.T) {
	t.Parallel()

	var stdout bytes.Buffer
	if err := run(t.Context(), []string{"version"}, &stdout); err != nil {
		t.Fatal(err)
	}
	if got, want := stdout.String(), version+"\n"; got != want {
		t.Errorf("stdout = %q, want %q", got, want)
	}
}

func TestServeStopsOnCancellation(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	server := newServer(ctx)
	server.Addr = "127.0.0.1:0"
	cancel()

	if err := serve(ctx, server); err != nil {
		t.Fatal(err)
	}
}
