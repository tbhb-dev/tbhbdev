// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-bff-web serves the web frontend backend.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	apiclient "go.tbhb.dev/tbhbdev/factory/api-clients/go"
)

var version = "dev"

func main() {
	upstream := os.Getenv("API_URL")
	if upstream == "" {
		log.Fatal("API_URL is required")
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	server := &http.Server{
		Addr:              ":8080",
		Handler:           handler(upstream),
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
		log.Fatal(err)
	}
	if err := <-drained; err != nil {
		log.Fatal(err)
	}
}

func handler(upstream string) http.Handler {
	client := &apiclient.ClientWithResponses{
		Client: &apiclient.Client{
			Server: strings.TrimSuffix(upstream, "/") + "/",
			Client: &http.Client{Timeout: 3 * time.Second},
		},
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/version", func(w http.ResponseWriter, r *http.Request) {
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
	})
	mux.HandleFunc("GET /api/v1/me", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusUnauthorized)
	})
	return mux
}
