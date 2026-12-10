// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package httpin serves the generated factory API over HTTP.
package httpin

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"time"

	"go.tbhb.dev/tbhbdev/factory/api/internal/gen"
)

// Serve listens until ctx is canceled, then drains the HTTP server.
func Serve(ctx context.Context, address, version string) error {
	var config net.ListenConfig
	listener, err := config.Listen(context.WithoutCancel(ctx), "tcp", address)
	if err != nil {
		return fmt.Errorf("listen for API: %w", err)
	}

	return serve(ctx, newServer(ctx, version), listener)
}

func newServer(ctx context.Context, version string) *http.Server {
	return &http.Server{
		Handler:           http.MaxBytesHandler(gen.Handler(api{version: version}), 0),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       5 * time.Second,
		WriteTimeout:      10 * time.Second,
		IdleTimeout:       30 * time.Second,
		BaseContext:       func(net.Listener) context.Context { return ctx },
	}
}

func serve(ctx context.Context, server *http.Server, listener net.Listener) error {
	stopped := make(chan error, 1)
	stop := context.AfterFunc(ctx, func() {
		shutdown, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
		defer cancel()

		stopped <- server.Shutdown(shutdown)
	})
	defer stop()

	if err := server.Serve(listener); !errors.Is(err, http.ErrServerClosed) {
		return fmt.Errorf("serve API: %w", err)
	}
	if err := <-stopped; err != nil {
		return fmt.Errorf("shut down API: %w", err)
	}

	return nil
}

type api struct{ version string }

func (a api) GetVersion(context.Context) gen.Version {
	return gen.Version{Version: a.version}
}

func (api) GetHealth(context.Context) {}

func (api) GetReadiness(ctx context.Context) bool {
	return ctx.Err() == nil
}
