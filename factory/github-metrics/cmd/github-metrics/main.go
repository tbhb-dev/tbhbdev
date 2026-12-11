// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command github-metrics runs the webhook receiver, queue worker and optional reconciler. The settings
// it reads are listed in the serve package.
//
// LISTEN_ADDR is the listen address and defaults to :8080. The health check
// probes that address, or loopback when its host is a wildcard.
//
// With -healthcheck the command probes the local health endpoint and exits
// 0 or 1, so a container health check works in an image that has no shell.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/output"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/receiver"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/cmd/service/serve"
)

const (
	version      = "0.0.0-dev"
	probeTimeout = 3 * time.Second
)

var errUnhealthy = errors.New("unexpected status")

func main() {
	healthcheck := flag.Bool("healthcheck", false, "probe the health endpoint and exit")
	repositories := flag.String("repositories", os.Getenv(serve.RepositoriesEnv),
		"comma-separated owner/name patterns with * globs and ! exclusions (env: "+serve.RepositoriesEnv+")")

	flag.Parse()

	addr := os.Getenv("LISTEN_ADDR")
	if addr == "" {
		addr = ":8080"
	}

	if *healthcheck {
		os.Exit(runHealthcheck(addr, os.Stderr))
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := serve.Run(ctx, addr, *repositories, version, os.Stdout)

	stop()

	if err != nil {
		os.Exit(1)
	}
}

// runHealthcheck probes the local health endpoint, writes a diagnostic on failure
// and returns the exit code.
func runHealthcheck(addr string, stderr io.Writer) int {
	err := probe(addr)
	if err == nil {
		return 0
	}

	streams := output.Streams{Stdout: io.Discard, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}

	writer, resolveErr := output.Resolve(nil, output.Plain, nil, streams)
	if resolveErr != nil {
		return 1
	}

	diagErr := writer.Diagnostic(err)
	if diagErr != nil {
		return 1
	}

	return 1
}

// probe asks the local health endpoint.
func probe(addr string) error {
	url, err := receiver.HealthURL(addr)
	if err != nil {
		return fmt.Errorf("health check: %w", err)
	}

	ctx, cancel := context.WithTimeout(context.Background(), probeTimeout)
	defer cancel()

	req, err := http.NewRequestWithContext( //nolint:gosec // The probe uses the operator-configured listener.
		ctx,
		http.MethodGet,
		url,
		nil,
	)
	if err != nil {
		return fmt.Errorf("health check request: %w", err)
	}

	resp, err := http.DefaultClient.Do(req) //nolint:gosec // own address
	if err != nil {
		return fmt.Errorf("health check: %w", err)
	}

	_ = resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("health check: %w: %d", errUnhealthy, resp.StatusCode)
	}

	return nil
}
