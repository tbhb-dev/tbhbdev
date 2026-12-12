// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package github builds a shared GitHub REST client for factory tools. Each
// request reserves quota, carries a token, travels over a pinned TLS connection,
// retries within a fixed limit, and ends within one deadline.
//
// # Production callers
//
// factory/cli/internal/adapters/githubcontent,
// factory/cli/internal/adapters/githubrepo,
// factory/github-metrics/internal/adapters/ghclient.
//
// # Test callers
//
// factory/support/github.
//
// # Planned consumers
//
// Additional tbhbdev-next adapters for command ports that read from or write to
// GitHub.
package github

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"time"

	gh "github.com/google/go-github/v93/github"
)

// ErrInvalidConfig reports a configuration that would let a request skip quota, a token or a deadline.
var ErrInvalidConfig = errors.New("github: invalid configuration")

// retryBackoff is the pause before the first retry; each later retry doubles it.
const retryBackoff = 100 * time.Millisecond

// Config describes one GitHub API origin and the rules every request follows.
type Config struct {
	// Roots holds the certificates to trust; nil trusts the system roots. It is unused when
	// Transport is set.
	Roots *x509.CertPool
	// Transport sends each guarded request. Nil builds a TLS 1.2 transport that trusts Roots.
	Transport http.RoundTripper
	// Token returns the bearer token for one request.
	Token func(context.Context) (string, error)
	// Reserve takes one quota slot, and fails when none is free. It runs before every attempt.
	Reserve func(context.Context) error
	// Origin is the https origin of the API, such as https://api.github.com.
	Origin string
	// Timeout bounds one call, retries and body read included.
	Timeout time.Duration
	// MaxRetries is how many times a GET or HEAD that got a 502, 503 or 504 is sent again.
	MaxRetries int
}

// New builds a REST client over one guarded HTTP client.
func New(cfg Config) (*gh.Client, error) {
	base, err := url.Parse(cfg.Origin)

	switch {
	case err != nil || base.Scheme != "https" || base.Host == "":
		return nil, fmt.Errorf("%w: an https origin is required, got %q", ErrInvalidConfig, cfg.Origin)
	case cfg.Reserve == nil || cfg.Token == nil:
		return nil, fmt.Errorf("%w: a quota reservation and a token source are required", ErrInvalidConfig)
	case cfg.Timeout <= 0 || cfg.MaxRetries < 0:
		return nil, fmt.Errorf("%w: the timeout must be positive and the retry limit not negative", ErrInvalidConfig)
	}

	transport := cfg.Transport
	if transport == nil {
		pinned := new(http.Transport)
		pinned.TLSClientConfig = new(tls.Config)
		pinned.TLSClientConfig.RootCAs = cfg.Roots
		pinned.TLSClientConfig.MinVersion = tls.VersionTLS12
		transport = pinned
	}

	client := httpClient(cfg, transport)

	rest, err := gh.NewClient(gh.WithHTTPClient(client), gh.WithURLs(&cfg.Origin, nil))
	if err != nil {
		return nil, fmt.Errorf("github: %w", err)
	}

	return rest, nil
}

// httpClient wraps base so every attempt reserves quota and carries a token, and so redirects and
// time are bounded.
func httpClient(cfg Config, base http.RoundTripper) *http.Client {
	client := new(http.Client)
	client.Timeout = cfg.Timeout
	client.Transport = &guard{base: base, cfg: cfg}
	client.CheckRedirect = func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}

	return client
}

// guard sends each request through the quota, the token and the retry rules.
type guard struct {
	base http.RoundTripper
	cfg  Config
}

func (g *guard) RoundTrip(req *http.Request) (*http.Response, error) {
	ctx := req.Context()
	backoff := retryBackoff

	for attempt := 0; ; attempt++ {
		resp, err := g.attempt(req)
		if err != nil || attempt >= g.cfg.MaxRetries || !retryable(req, resp) {
			return resp, err
		}

		closeErr := resp.Body.Close()
		if closeErr != nil {
			return nil, fmt.Errorf("github: close retried response: %w", closeErr)
		}

		timer := time.NewTimer(backoff)
		select {
		case <-ctx.Done():
			timer.Stop()

			return nil, fmt.Errorf("github: %w", ctx.Err())
		case <-timer.C:
		}

		backoff *= 2
	}
}

// attempt reserves one slot, then sends one request. Without a slot nothing is sent.
func (g *guard) attempt(req *http.Request) (*http.Response, error) {
	ctx := req.Context()

	err := ctx.Err()
	if err != nil {
		return nil, fmt.Errorf("github: %w", err)
	}

	err = g.cfg.Reserve(ctx)
	if err != nil {
		return nil, fmt.Errorf("github: reserve: %w", err)
	}

	tok, err := g.cfg.Token(ctx)
	if err != nil {
		return nil, fmt.Errorf("github: token: %w", err)
	}

	out := req.Clone(ctx)
	out.Header.Set("Authorization", "Bearer "+tok)

	resp, err := g.base.RoundTrip(out)
	if err != nil {
		return nil, fmt.Errorf("github: %w", err)
	}

	return resp, nil
}

func retryable(req *http.Request, resp *http.Response) bool {
	if req.Method != http.MethodGet && req.Method != http.MethodHead {
		return false
	}

	switch resp.StatusCode {
	case http.StatusBadGateway, http.StatusServiceUnavailable, http.StatusGatewayTimeout:
		return true
	default:
		return false
	}
}
