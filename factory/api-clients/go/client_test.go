// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package apiclient_test

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"

	apiclient "go.tbhb.dev/tbhbdev/factory/api-clients/go"
)

func TestGetVersion(t *testing.T) {
	t.Parallel()

	server := httptest.NewServer(
		http.HandlerFunc(func(writer http.ResponseWriter, r *http.Request) {
			if r.Method != http.MethodGet || r.URL.Path != "/v1/version" {
				t.Errorf("request = %s %s, want GET /v1/version", r.Method, r.URL.Path)
				writer.WriteHeader(http.StatusNotFound)

				return
			}

			writer.Header().Set("Content-Type", "application/json")

			_, err := fmt.Fprint(writer, `{"version":"1.2.3"}`)
			if err != nil {
				t.Error(err)
			}
		}),
	)
	defer server.Close()

	client, err := apiclient.NewClientWithResponses(server.URL)
	if err != nil || client == nil {
		t.Errorf("NewClientWithResponses() = %v, %v", client, err)

		return
	}

	response, err := client.GetVersionWithResponse(t.Context())
	if err != nil || response == nil {
		t.Errorf("GetVersionWithResponse() = %v, %v", response, err)

		return
	}

	if response.JSON200 == nil || response.JSON200.Version != "1.2.3" {
		t.Fatalf("version response = %+v, want 1.2.3", response.JSON200)
	}
}
