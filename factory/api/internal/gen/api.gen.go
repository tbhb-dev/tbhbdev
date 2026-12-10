// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Code generated from the factory API contract. DO NOT EDIT.

// Package gen serves the factory API contract over HTTP.
package gen

import (
	"context"
	"encoding/json"
	"net/http"
)

type Version struct {
	Version string `json:"version"`
}

// StrictServer defines the typed operations behind the HTTP routes.
type StrictServer interface {
	GetVersion(context.Context) Version
	GetHealth(context.Context)
	GetReadiness(context.Context) bool
}

// Handler routes requests to the operation declared in the contract.
func Handler(server StrictServer) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/version", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(server.GetVersion(r.Context()))
	})
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		server.GetHealth(r.Context())
		w.WriteHeader(200)
	})
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		if !server.GetReadiness(r.Context()) {
			w.WriteHeader(503)
			return
		}

		w.WriteHeader(200)
	})

	return mux
}
