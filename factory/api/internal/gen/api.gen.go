// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Code generated from the factory OpenAPI contract. DO NOT EDIT.
package gen

import (
	"context"
	"encoding/json"
	"net/http"
)

type Version struct {
	Version string `json:"version"`
}

type StrictServerInterface interface {
	GetVersion(context.Context) GetVersionResponse
	GetHealth(context.Context) GetHealthResponse
	GetReadiness(context.Context) GetReadinessResponse
}

type GetVersionResponse Version

func (resp GetVersionResponse) write(w http.ResponseWriter) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(200)
	_ = json.NewEncoder(w).Encode(resp)
}

type GetHealthResponse struct{}

func (resp GetHealthResponse) write(w http.ResponseWriter) {
	w.WriteHeader(200)
}

type GetReadinessResponse int

const (
	GetReadiness200Response GetReadinessResponse = 200
	GetReadiness503Response GetReadinessResponse = 503
)

func (resp GetReadinessResponse) write(w http.ResponseWriter) {
	w.WriteHeader(int(resp))
}

func NewStrictHandler(server StrictServerInterface) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/version", func(w http.ResponseWriter, r *http.Request) {
		server.GetVersion(r.Context()).write(w)
	})
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		server.GetHealth(r.Context()).write(w)
	})
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		server.GetReadiness(r.Context()).write(w)
	})
	return mux
}
