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

// Database is the factory database as the API reads it.
type Database interface {
	Ping(ctx context.Context) error
	SchemaVersion(ctx context.Context) (string, error)
}

// Serve listens until ctx is canceled, then drains the HTTP server.
func Serve(ctx context.Context, address, version, environment, digests string, db interface {
	Database
	sessionStore
}, signIn SignIn) error {
	callers, err := parseCallerTokens(environment, digests)
	if err != nil {
		return err
	}
	var config net.ListenConfig
	listener, err := config.Listen(context.WithoutCancel(ctx), "tcp", address)
	if err != nil {
		return fmt.Errorf("listen for API: %w", err)
	}

	return serve(ctx, newServer(ctx, callers, api{version: version, db: db, signIn: signIn, sessions: db}), listener)
}

func newServer(ctx context.Context, callers callerTokens, handler api) *http.Server {
	mux := http.NewServeMux()
	mux.Handle("/", gen.Handler(handler))
	mux.HandleFunc("GET /v1/sessions/{id}", handler.getSession)
	mux.HandleFunc("DELETE /v1/sessions/{id}", handler.revokeSession)

	return &http.Server{
		Handler:           callers.guard(mux),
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

// probeTimeout bounds each database call, so a hung database fails a probe instead of stalling it.
const probeTimeout = 2 * time.Second

type api struct {
	version         string
	db              Database
	signIn          SignIn
	sessions        sessionStore
	githubTransport http.RoundTripper
}

func (a api) GetVersion(context.Context) gen.Version {
	return gen.Version{Version: a.version}
}

func (a api) GetSchema(ctx context.Context) (gen.Schema, bool) {
	ctx, cancel := context.WithTimeout(ctx, probeTimeout)
	defer cancel()

	version, err := a.db.SchemaVersion(ctx)

	return gen.Schema{Version: version}, err == nil
}

func (api) GetHealth(context.Context) {}

func (a api) GetReadiness(ctx context.Context) bool {
	ctx, cancel := context.WithTimeout(ctx, probeTimeout)
	defer cancel()

	return a.db.Ping(ctx) == nil
}
