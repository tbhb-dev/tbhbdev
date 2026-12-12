// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli validates the service configuration and runs the web frontend backend.
package cli

import (
	"bytes"
	"context"
	"io"
	"log/slog"
	"net/url"
	"os"
	"path/filepath"

	"github.com/tbhb-dev/tbhbdev/factory/auth/session"
	"go.tbhb.dev/tbhbdev/factory/bff/internal/adapters/httpin"
)

// Run serves the web BFF until ctx is canceled or serving fails.
func Run(ctx context.Context, env func(string) string, stderr io.Writer) int {
	logger := slog.New(slog.NewTextHandler(stderr, nil))
	apiURL := env("API_URL")
	upstream, err := url.ParseRequestURI(apiURL)
	if err != nil || upstream.Host == "" || (upstream.Scheme != "http" && upstream.Scheme != "https") {
		logger.ErrorContext(ctx, "API_URL must be an absolute HTTP or HTTPS URL")
		return 1
	}
	origin, err := url.ParseRequestURI(env("WEB_ORIGIN"))
	if err != nil || origin.Scheme != "https" || origin.Host == "" || origin.Path != "" {
		logger.ErrorContext(ctx, "WEB_ORIGIN must be an HTTPS origin such as https://factory.example")
		return 1
	}
	keys, err := session.LoadKeys(env("SESSION_KEYS_FILE"))
	if err != nil {
		logger.ErrorContext(ctx, "Read SESSION_KEYS_FILE", "error", err)
		return 1
	}
	token, err := os.ReadFile(filepath.Clean(env("API_TOKEN_FILE")))
	clientID := env("GITHUB_CLIENT_ID")
	if err != nil || len(bytes.TrimSpace(token)) == 0 || clientID == "" {
		logger.ErrorContext(ctx, "Set API_TOKEN_FILE to a service token file and GITHUB_CLIENT_ID")
		return 1
	}
	cfg := httpin.Config{
		Keys: keys, Upstream: apiURL, Token: string(bytes.TrimSpace(token)),
		GitHubClientID: clientID, Origin: origin.String(),
	}
	if err := httpin.Serve(ctx, cfg); err != nil {
		logger.ErrorContext(ctx, "Web frontend backend stopped", "error", err)
		return 1
	}
	return 0
}
