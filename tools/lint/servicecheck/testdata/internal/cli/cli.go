// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli holds the service wiring.
package cli

import (
	"context"
	"io"
	"net/http"
)

type Invocation struct {
	Args  []string
	Stdin io.Reader
}

func Run(context.Context, Invocation, io.Writer, func(string) string) int {
	return 0
}

func routes(mux *http.ServeMux, handler http.HandlerFunc) {
	mux.HandleFunc("GET /healthz", handler)
	mux.HandleFunc("GET /readyz", handler)
}
