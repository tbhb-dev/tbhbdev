// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package httpserver runs the events service's HTTP listener.
package httpserver

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"time"

	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/health"
)

const (
	readHeaderTimeout = 5 * time.Second
	readTimeout       = 10 * time.Second
	writeTimeout      = 10 * time.Second
	idleTimeout       = time.Minute
	drainTimeout      = 20 * time.Second
	probeTimeout      = 5 * time.Second
)

func handler(state *health.State, webhook http.Handler) http.Handler {
	mux := http.NewServeMux()
	mux.Handle("/webhooks/github", webhook)

	mux.HandleFunc("GET /healthz", func(writer http.ResponseWriter, _ *http.Request) {
		writer.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /readyz", func(writer http.ResponseWriter, _ *http.Request) {
		if !state.Ready() {
			writer.WriteHeader(http.StatusServiceUnavailable)

			return
		}

		writer.WriteHeader(http.StatusOK)
	})

	return mux
}

// Serve listens on addr until ctx is canceled, then fails readiness and drains in-flight requests.
func Serve(ctx context.Context, addr string, state *health.State, webhook http.Handler) error {
	var lc net.ListenConfig

	listener, err := lc.Listen(ctx, "tcp", addr)
	if err != nil {
		return fmt.Errorf("listen on %q: %w", addr, err)
	}

	srv := new(http.Server)
	srv.Handler = handler(state, webhook)
	srv.ReadHeaderTimeout = readHeaderTimeout
	srv.ReadTimeout = readTimeout
	srv.WriteTimeout = writeTimeout
	srv.IdleTimeout = idleTimeout

	served := make(chan error, 1)

	go func() { served <- srv.Serve(listener) }()

	select {
	case err = <-served:
		return fmt.Errorf("serve on %q: %w", addr, err)
	case <-ctx.Done():
	}

	state.SetReady(false)

	drainCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), drainTimeout)
	defer cancel()

	err = srv.Shutdown(drainCtx)
	if err != nil {
		return fmt.Errorf("drain: %w", err)
	}

	return nil
}

// Probe requests /healthz of a service that listens on addr and fails unless it answers 200.
func Probe(ctx context.Context, addr string) error {
	host, port, err := net.SplitHostPort(addr)
	if err != nil {
		return fmt.Errorf("parse address %q: %w", addr, err)
	}

	if host == "" {
		host = "127.0.0.1"
	}

	ctx, cancel := context.WithTimeout(ctx, probeTimeout)
	defer cancel()

	target := "http://" + net.JoinHostPort(host, port) + "/healthz"

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, target, nil)
	if err != nil {
		return fmt.Errorf("build request: %w", err)
	}

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return fmt.Errorf("probe %s: %w", target, err)
	}

	defer func() { _ = resp.Body.Close() }()

	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("probe %s: %w: %s", target, errUnhealthy, resp.Status)
	}

	return nil
}

var errUnhealthy = errors.New("unhealthy")
