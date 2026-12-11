// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package httpserver serves and probes the dispatcher's loopback health routes.
package httpserver

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/netip"
	"time"
)

const (
	requestTimeout = 5 * time.Second
	idleTimeout    = time.Minute
	drainTimeout   = 20 * time.Second
	probeTimeout   = 5 * time.Second
	maxBodyBytes   = 1 << 10
)

var errUnhealthy = errors.New("dispatcher is unhealthy")

// Serve answers health requests until ctx is canceled, then drains the listener.
func Serve(ctx context.Context, addr netip.AddrPort) error {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(http.ResponseWriter, *http.Request) {})
	mux.HandleFunc("GET /readyz", func(writer http.ResponseWriter, _ *http.Request) {
		if ctx.Err() != nil {
			writer.WriteHeader(http.StatusServiceUnavailable)
		}
	})

	server := new(http.Server)
	server.Addr = addr.String()
	server.Handler = http.MaxBytesHandler(mux, maxBodyBytes)
	server.ReadHeaderTimeout = requestTimeout
	server.ReadTimeout = requestTimeout
	server.WriteTimeout = requestTimeout
	server.IdleTimeout = idleTimeout

	exited := make(chan error, 1)
	go func() { exited <- server.ListenAndServe() }()

	select {
	case err := <-exited:
		return fmt.Errorf("answer health: %w", err)
	case <-ctx.Done():
	}

	drain, cancel := context.WithTimeout(context.WithoutCancel(ctx), drainTimeout)
	defer cancel()

	err := server.Shutdown(drain)
	serveErr := <-exited

	if err != nil {
		return fmt.Errorf("drain health listener: %w", err)
	}

	if !errors.Is(serveErr, http.ErrServerClosed) {
		return fmt.Errorf("answer health: %w", serveErr)
	}

	return nil
}

// Probe requests /healthz and requires a successful response.
func Probe(ctx context.Context, addr netip.AddrPort) error {
	ctx, cancel := context.WithTimeout(ctx, probeTimeout)
	defer cancel()

	target := "http://" + addr.String() + "/healthz"

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, target, nil)
	if err != nil {
		return fmt.Errorf("build health request: %w", err)
	}

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return fmt.Errorf("request health: %w", err)
	}

	defer func() { _ = resp.Body.Close() }()

	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("%w: %s", errUnhealthy, resp.Status)
	}

	return nil
}
