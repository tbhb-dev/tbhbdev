// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-api serves the factory API.
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"go.tbhb.dev/tbhbdev/factory/api/internal/gen"
)

var (
	version  = "dev"
	errUsage = errors.New("usage: tbhbdev-api serve|version")
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx, os.Args[1:], os.Stdout)
	stop()

	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run(ctx context.Context, args []string, stdout io.Writer) error {
	if len(args) != 1 {
		return errUsage
	}

	switch args[0] {
	case "serve":
		return serve(ctx, newServer(ctx))
	case "version":
		if _, err := fmt.Fprintln(stdout, version); err != nil {
			return fmt.Errorf("print version: %w", err)
		}

		return nil
	default:
		return errUsage
	}
}

func newServer(ctx context.Context) *http.Server {
	return &http.Server{
		Addr:              ":8080",
		Handler:           http.MaxBytesHandler(gen.Handler(api{}), 0),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       5 * time.Second,
		WriteTimeout:      10 * time.Second,
		IdleTimeout:       30 * time.Second,
		BaseContext:       func(net.Listener) context.Context { return ctx },
	}
}

func serve(ctx context.Context, server *http.Server) error {
	stopped := make(chan error, 1)
	stop := context.AfterFunc(ctx, func() {
		shutdown, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
		defer cancel()

		stopped <- server.Shutdown(shutdown)
	})
	defer stop()

	if err := server.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
		return fmt.Errorf("serve API: %w", err)
	}
	if err := <-stopped; err != nil {
		return fmt.Errorf("shut down API: %w", err)
	}

	return nil
}

type api struct{}

func (api) GetVersion(context.Context) gen.Version {
	return gen.Version{Version: version}
}

func (api) GetHealth(context.Context) {}

func (api) GetReadiness(ctx context.Context) bool {
	return ctx.Err() == nil
}
