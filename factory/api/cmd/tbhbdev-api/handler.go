// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"net/http"

	"go.tbhb.dev/tbhbdev/factory/api/internal/gen"
)

type endpoints struct{}

func newHandler() http.Handler {
	return gen.NewStrictHandler(endpoints{})
}

func (endpoints) GetVersion(context.Context) gen.GetVersionResponse {
	return gen.GetVersionResponse{Version: version}
}

func (endpoints) GetHealth(context.Context) gen.GetHealthResponse {
	return gen.GetHealthResponse{}
}

func (endpoints) GetReadiness(context.Context) gen.GetReadinessResponse {
	return gen.GetReadiness200Response
}
