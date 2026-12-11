// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli validates the service configuration and runs the web frontend backend.
package cli

import (
	"context"
	"io"
	"log/slog"
	"net/url"

	"go.tbhb.dev/tbhbdev/factory/bff/internal/adapters/httpin"
)

// Run serves the web BFF until ctx is canceled or serving fails.
func Run(ctx context.Context, apiURL string, stderr io.Writer) int {
	logger := slog.New(slog.NewTextHandler(stderr, nil))
	upstream, err := url.ParseRequestURI(apiURL)
	if err != nil || upstream.Host == "" || (upstream.Scheme != "http" && upstream.Scheme != "https") {
		logger.ErrorContext(ctx, "API_URL must be an absolute HTTP or HTTPS URL")
		return 1
	}
	if err := httpin.Serve(ctx, upstream); err != nil {
		logger.ErrorContext(ctx, "Web frontend backend stopped", "error", err)
		return 1
	}
	return 0
}
