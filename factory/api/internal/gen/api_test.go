// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package gen_test

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/api/internal/gen"
)

type unavailableServer struct{}

func (unavailableServer) GetVersion(context.Context) gen.GetVersionResponse {
	return gen.GetVersionResponse{Version: "test"}
}

func (unavailableServer) GetHealth(context.Context) gen.GetHealthResponse {
	return gen.GetHealthResponse{}
}

func (unavailableServer) GetReadiness(context.Context) gen.GetReadinessResponse {
	return gen.GetReadiness503Response
}

func TestReadinessResponse(t *testing.T) {
	t.Parallel()
	response := httptest.NewRecorder()
	request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/readyz", nil)
	gen.NewStrictHandler(unavailableServer{}).ServeHTTP(response, request)
	if response.Code != http.StatusServiceUnavailable {
		t.Errorf("GET /readyz status = %d, want 503", response.Code)
	}
}
