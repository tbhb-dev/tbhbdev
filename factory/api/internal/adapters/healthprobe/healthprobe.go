// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package healthprobe checks the liveness endpoint of the API.
package healthprobe

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"time"
)

var errUnhealthy = errors.New("unhealthy response")

// Check probes /healthz on the API's listen address.
func Check(ctx context.Context, address string) error {
	host, port, err := net.SplitHostPort(address)
	if err != nil {
		return fmt.Errorf("parse listen address: %w", err)
	}
	switch host {
	case "", "0.0.0.0":
		host = "127.0.0.1"
	case "::":
		host = "::1"
	}

	target := "http://" + net.JoinHostPort(host, port) + "/healthz"
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, target, nil)
	if err != nil {
		return fmt.Errorf("build health request: %w", err)
	}

	client := http.Client{
		Timeout:       5 * time.Second,
		Transport:     &http.Transport{DisableKeepAlives: true},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	response, err := client.Do(request)
	if err != nil {
		return fmt.Errorf("request health: %w", err)
	}
	defer func() { _ = response.Body.Close() }()

	if response.StatusCode != http.StatusOK {
		return fmt.Errorf("%w: HTTP %d", errUnhealthy, response.StatusCode)
	}

	return nil
}
