// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package apiclient

import (
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestGetVersion(t *testing.T) {
	t.Parallel()

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/v1/version" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"version":"dev"}`)
	}))
	defer server.Close()

	client, err := NewClientWithResponses(server.URL)
	if err != nil {
		t.Fatal(err)
		return
	}
	response, err := client.GetVersionWithResponse(t.Context())
	if err != nil {
		t.Fatal(err)
		return
	}
	if response.JSON200 == nil || response.JSON200.Version != "dev" {
		t.Fatalf("GetVersion response = %+v, want version dev", response)
	}
}
