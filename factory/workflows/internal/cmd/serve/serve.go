// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package serve is the serve leaf: it answers the HTTP version check until a signal drains it.
package serve

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"time"
)

const (
	readHeaderTimeout = 5 * time.Second
	readTimeout       = 10 * time.Second
	writeTimeout      = 10 * time.Second
	idleTimeout       = time.Minute
	drainTimeout      = 20 * time.Second
	maxBodyBytes      = 1 << 10
)

// Handler answers GET /healthz with 200 and GET /version with 200 and the build version.
func Handler(version string) http.Handler {
	mux := http.NewServeMux()

	mux.HandleFunc("GET /healthz", func(writer http.ResponseWriter, _ *http.Request) {
		writer.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /version", func(writer http.ResponseWriter, _ *http.Request) {
		writer.Header().Set("Content-Type", "text/plain; charset=utf-8")
		writer.WriteHeader(http.StatusOK)

		_, err := io.WriteString(writer, version+"\n")
		if err != nil {
			return
		}
	})

	return http.MaxBytesHandler(mux, maxBodyBytes)
}

// Run serves on listen until ctx is canceled, then drains in-flight requests.
func Run(ctx context.Context, listen, version string) error {
	var lc net.ListenConfig

	listener, err := lc.Listen(ctx, "tcp", listen)
	if err != nil {
		return fmt.Errorf("listen on %q: %w", listen, err)
	}

	srv := new(http.Server)
	srv.Handler = Handler(version)
	srv.ReadHeaderTimeout = readHeaderTimeout
	srv.ReadTimeout = readTimeout
	srv.WriteTimeout = writeTimeout
	srv.IdleTimeout = idleTimeout

	served := make(chan error, 1)

	go func() { served <- srv.Serve(listener) }()

	select {
	case err = <-served:
		return fmt.Errorf("serve on %q: %w", listen, err)
	case <-ctx.Done():
	}

	drainCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), drainTimeout)
	defer cancel()

	err = srv.Shutdown(drainCtx)
	if err != nil && !errors.Is(err, http.ErrServerClosed) {
		return fmt.Errorf("drain: %w", err)
	}

	return nil
}
