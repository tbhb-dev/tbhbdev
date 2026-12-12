// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package gen

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

type startingServer struct{}

func (startingServer) CreateSession(http.ResponseWriter, *http.Request) {}

func (startingServer) GetHealth(context.Context) {}

func (startingServer) GetReadiness(context.Context) bool { return false }

func (startingServer) GetSchema(context.Context) (Schema, bool) { return Schema{}, false }

func (startingServer) GetVersion(context.Context) Version { return Version{Version: "dev"} }

func TestReadinessBeforeServerAcceptsTraffic(t *testing.T) {
	t.Parallel()

	request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/readyz", nil)
	response := httptest.NewRecorder()
	Handler(startingServer{}).ServeHTTP(response, request)

	if got := response.Code; got != http.StatusServiceUnavailable {
		t.Errorf("status = %d, want %d", got, http.StatusServiceUnavailable)
	}
}
