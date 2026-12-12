// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/receiver"
)

const probeTimeout = 3 * time.Second

var errUnhealthy = errors.New("unexpected status")

// runHealthcheck probes the local health endpoint, writes a diagnostic on failure
// and returns the exit code.
func runHealthcheck(ctx context.Context, addr string, stderr io.Writer) int {
	err := probe(ctx, addr)
	if err == nil {
		return 0
	}

	return failed(stderr, err)
}

// probe asks the local health endpoint.
func probe(parent context.Context, addr string) error {
	url, err := receiver.HealthURL(addr)
	if err != nil {
		return fmt.Errorf("health check: %w", err)
	}

	ctx, cancel := context.WithTimeout(parent, probeTimeout)
	defer cancel()

	req, err := http.NewRequestWithContext(
		ctx,
		http.MethodGet,
		url,
		nil,
	)
	if err != nil {
		return fmt.Errorf("health check request: %w", err)
	}

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return fmt.Errorf("health check: %w", err)
	}

	_ = resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("health check: %w: %d", errUnhealthy, resp.StatusCode)
	}

	return nil
}
