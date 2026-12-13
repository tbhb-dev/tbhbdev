// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli validates the service configuration and runs the web frontend backend.
package cli

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/url"
	"os"
	"path/filepath"
	"strings"

	"github.com/tbhb-dev/tbhbdev/factory/auth/session"
	"go.tbhb.dev/tbhbdev/factory/bff/internal/adapters/httpin"
)

// signInSettings are the settings that turn sign-in on, all or none.
var signInSettings = []string{"WEB_ORIGIN", "GITHUB_CLIENT_ID", "SESSION_KEYS_FILE", "API_TOKEN_FILE"}

// Run serves the web BFF until ctx is canceled or serving fails.
func Run(ctx context.Context, env func(string) string, stderr io.Writer) int {
	logger := slog.New(slog.NewTextHandler(stderr, nil))
	cfg, err := configure(env)
	if err != nil {
		logger.ErrorContext(ctx, err.Error())
		return 1
	}
	if cfg.Origin == "" {
		logger.InfoContext(ctx, "Sign-in is off: none of "+strings.Join(signInSettings, ", ")+" is set")
	}
	return serve(ctx, cfg, logger, "Web frontend backend stopped")
}

// RunIOS serves the iOS BFF until ctx is canceled or serving fails.
func RunIOS(ctx context.Context, env func(string) string, stderr io.Writer) int {
	logger := slog.New(slog.NewTextHandler(stderr, nil))
	cfg, err := configureIOS(env)
	if err != nil {
		logger.ErrorContext(ctx, err.Error())
		return 1
	}
	return serve(ctx, cfg, logger, "iOS frontend backend stopped")
}

func serve(ctx context.Context, cfg httpin.Config, logger *slog.Logger, stoppedMsg string) int {
	if err := httpin.Serve(ctx, cfg); err != nil {
		logger.ErrorContext(ctx, stoppedMsg, "error", err)
		return 1
	}
	return 0
}

// RunMacOS serves the macOS BFF until ctx is canceled or serving fails.
func RunMacOS(ctx context.Context, env func(string) string, stderr io.Writer) int {
	logger := slog.New(slog.NewTextHandler(stderr, nil))
	apiURL, err := configureAPIURL(env)
	if err != nil {
		logger.ErrorContext(ctx, err.Error())
		return 1
	}
	if err := httpin.ServeMacOS(ctx, httpin.Config{Upstream: apiURL}); err != nil {
		logger.ErrorContext(ctx, "macOS frontend backend stopped", "error", err)
		return 1
	}
	return 0
}

func configureAPIURL(env func(string) string) (string, error) {
	apiURL := env("API_URL")
	upstream, err := url.ParseRequestURI(apiURL)
	if err != nil || upstream.Host == "" || (upstream.Scheme != "http" && upstream.Scheme != "https") {
		return "", errors.New("API_URL must be an absolute HTTP or HTTPS URL")
	}
	return apiURL, nil
}

func configureIOS(env func(string) string) (httpin.Config, error) {
	apiURL, err := configureAPIURL(env)
	if err != nil {
		return httpin.Config{}, err
	}
	return httpin.Config{Upstream: apiURL, IOS: true}, nil
}

// configure reads the settings. With none of the sign-in settings it leaves sign-in off.
func configure(env func(string) string) (httpin.Config, error) {
	apiURL, err := configureAPIURL(env)
	if err != nil {
		return httpin.Config{}, err
	}
	var missing []string
	for _, name := range signInSettings {
		if env(name) == "" {
			missing = append(missing, name)
		}
	}
	if len(missing) == len(signInSettings) {
		return httpin.Config{Upstream: apiURL}, nil
	}
	if len(missing) > 0 {
		return httpin.Config{}, fmt.Errorf("sign-in needs all of its settings; missing %s", strings.Join(missing, ", "))
	}
	origin, err := url.ParseRequestURI(env("WEB_ORIGIN"))
	if err != nil || origin.Scheme != "https" || origin.Host == "" || origin.Path != "" {
		return httpin.Config{}, errors.New("WEB_ORIGIN must be an HTTPS origin such as https://factory.example")
	}
	keys, err := session.LoadKeys(env("SESSION_KEYS_FILE"))
	if err != nil {
		return httpin.Config{}, fmt.Errorf("read SESSION_KEYS_FILE: %w", err)
	}
	token, err := os.ReadFile(filepath.Clean(env("API_TOKEN_FILE")))
	if err != nil || len(bytes.TrimSpace(token)) == 0 {
		return httpin.Config{}, errors.New("API_TOKEN_FILE must be a service token file")
	}

	return httpin.Config{
		Keys: keys, Upstream: apiURL, Token: string(bytes.TrimSpace(token)),
		GitHubClientID: env("GITHUB_CLIENT_ID"), Origin: origin.String(),
	}, nil
}
