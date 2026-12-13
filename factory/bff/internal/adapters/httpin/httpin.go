// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package httpin serves the web frontend backend over HTTP.
package httpin

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"

	apiclient "go.tbhb.dev/tbhbdev/factory/api-clients/go"
)

var version = "dev"

// Serve listens on the BFF port until ctx is canceled, then drains the server.
func Serve(ctx context.Context, cfg Config) error {
	return serve(ctx, handler(ctx, cfg), "web BFF")
}

// ServeMacOS listens on the BFF port for the macOS backend until ctx is canceled.
func ServeMacOS(ctx context.Context, cfg Config) error {
	return serve(ctx, macosHandler(ctx, cfg), "macOS BFF")
}

func serve(ctx context.Context, h http.Handler, name string) error {
	server := &http.Server{
		Addr:              ":8080",
		Handler:           http.MaxBytesHandler(h, 0),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       5 * time.Second,
		WriteTimeout:      10 * time.Second,
		IdleTimeout:       30 * time.Second,
	}
	drained := make(chan error, 1)
	stopDrain := context.AfterFunc(ctx, func() {
		shutdown, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		drained <- server.Shutdown(shutdown)
	})
	defer stopDrain()

	if err := server.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
		return fmt.Errorf("serve %s: %w", name, err)
	}
	if err := <-drained; err != nil {
		return fmt.Errorf("shut down %s: %w", name, err)
	}
	return nil
}

func baseMux(ctx context.Context, cfg Config) (*http.ServeMux, *apiclient.ClientWithResponses) {
	client := &apiclient.ClientWithResponses{
		Client: &apiclient.Client{
			Server: strings.TrimSuffix(cfg.Upstream, "/") + "/",
			Client: &http.Client{Timeout: 3 * time.Second},
		},
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		if ctx.Err() != nil {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		response, err := client.GetReadinessWithResponse(r.Context())
		if err != nil || response.StatusCode() != http.StatusOK || ctx.Err() != nil {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	return mux, client
}

func serveVersion(client *apiclient.ClientWithResponses) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		response, err := client.GetVersionWithResponse(r.Context())
		if err != nil || response.JSON200 == nil || response.JSON200.Version == "" {
			w.WriteHeader(http.StatusBadGateway)
			return
		}

		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(struct {
			Version    string `json:"version"`
			APIVersion string `json:"apiVersion"`
		}{version, response.JSON200.Version})
	}
}

func handler(ctx context.Context, cfg Config) http.Handler {
	mux, client := baseMux(ctx, cfg)
	versionPath := "/api/v1/version"
	if cfg.IOS {
		versionPath = "/bff/ios/v1/version"
	}
	mux.HandleFunc("GET "+versionPath, serveVersion(client))
	if !cfg.IOS {
		me := func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusUnauthorized) }
		if cfg.Origin != "" {
			signIn := newAuth(cfg)
			me = signIn.me
			mux.HandleFunc("GET /auth/login/{provider}", providerOnly(signIn.login))
			mux.HandleFunc("GET /auth/callback/{provider}", providerOnly(signIn.callback))
			mux.HandleFunc("POST /auth/logout", signIn.logout)
		}
		mux.HandleFunc("GET /api/v1/me", me)
	}
	return mux
}

func macosHandler(ctx context.Context, cfg Config) http.Handler {
	mux, client := baseMux(ctx, cfg)
	mux.HandleFunc("GET /bff/macos/v1/version", serveVersion(client))
	return mux
}

// providerOnly answers 404 for any sign-in provider but GitHub.
func providerOnly(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if r.PathValue("provider") != "github" {
			http.NotFound(w, r)
			return
		}
		next(w, r)
	}
}
