// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package github builds guarded REST and GraphQL clients for factory tools. Each
// request reserves quota, carries a token, uses a trusted transport, and ends within one
// deadline. Only bodyless REST reads are retried.
package github

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"strings"
	"time"

	gh "github.com/google/go-github/v93/github"
)

// ErrInvalidConfig reports a configuration that would let a request skip quota, a token or a deadline.
var ErrInvalidConfig = errors.New("github: invalid configuration")

// ErrRequestNotAllowed reports a request outside the client's origin or HTTP permissions.
var ErrRequestNotAllowed = errors.New("github: request not allowed")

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
	// MaxRetries is how many times a bodyless GET or HEAD that got a 502, 503 or 504 is sent again.
	MaxRetries int
}

type permission uint8

const (
	restWrite permission = iota
	restRead
	graphQLPost
)

// New builds a guarded REST client for callers that need to write.
func New(cfg Config) (*gh.Client, error) {
	return newREST(cfg, restWrite)
}

// NewReader builds a guarded REST client that permits only GET and HEAD.
func NewReader(cfg Config) (*gh.Client, error) {
	return newREST(cfg, restRead)
}

func newREST(cfg Config, access permission) (*gh.Client, error) {
	client, base, err := httpClient(cfg, access)
	if err != nil {
		return nil, err
	}

	origin := base.String()

	rest, err := gh.NewClient(gh.WithHTTPClient(client), gh.WithURLs(&origin, nil))
	if err != nil {
		return nil, fmt.Errorf("github: %w", err)
	}

	return rest, nil
}

// httpClient gives both clients the same trust, redirect, and deadline rules.
func httpClient(cfg Config, access permission) (*http.Client, *url.URL, error) {
	base, err := url.Parse(cfg.Origin)

	switch {
	case err != nil || base.Scheme != "https" || base.Hostname() == "":
		return nil, nil, fmt.Errorf("%w: an https origin is required", ErrInvalidConfig)
	case base.User != nil || base.ForceQuery || base.RawQuery != "" || base.Fragment != "":
		return nil, nil, fmt.Errorf(
			"%w: the origin cannot include credentials, a query or a fragment",
			ErrInvalidConfig,
		)
	case cfg.Reserve == nil || cfg.Token == nil:
		return nil, nil, fmt.Errorf("%w: a quota reservation and a token source are required", ErrInvalidConfig)
	case cfg.Timeout <= 0 || cfg.MaxRetries < 0:
		return nil, nil, fmt.Errorf(
			"%w: the timeout must be positive and the retry limit not negative",
			ErrInvalidConfig,
		)
	}

	if access == graphQLPost {
		base = base.JoinPath("graphql")
		base.Path = "/" + strings.TrimPrefix(base.Path, "/")
	}

	transport := cfg.Transport
	if transport == nil {
		pinned := new(http.Transport)
		pinned.TLSClientConfig = new(tls.Config)
		pinned.TLSClientConfig.RootCAs = cfg.Roots
		pinned.TLSClientConfig.MinVersion = tls.VersionTLS12
		transport = pinned
	}

	client := new(http.Client)
	client.Timeout = cfg.Timeout
	client.Transport = &guard{base: transport, cfg: cfg, endpoint: base, access: access}
	client.CheckRedirect = func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}

	return client, base, nil
}

// guard sends each request through the quota, the token and the retry rules.
type guard struct {
	base     http.RoundTripper
	endpoint *url.URL
	cfg      Config
	access   permission
}

func (g *guard) RoundTrip(req *http.Request) (*http.Response, error) {
	if req.URL.Scheme != "https" || !strings.EqualFold(req.URL.Host, g.endpoint.Host) ||
		(req.Host != "" && !strings.EqualFold(req.Host, g.endpoint.Host)) {
		return refuse(req, ErrRequestNotAllowed)
	}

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
	switch {
	case g.access == restRead && req.Method != http.MethodGet && req.Method != http.MethodHead:
		return refuse(req, ErrRequestNotAllowed)
	case g.access == graphQLPost && (req.Method != http.MethodPost || req.URL.Path != g.endpoint.Path):
		return refuse(req, ErrRequestNotAllowed)
	}

	ctx := req.Context()

	err := ctx.Err()
	if err != nil {
		return refuse(req, fmt.Errorf("github: %w", err))
	}

	err = g.cfg.Reserve(ctx)
	if err != nil {
		return refuse(req, fmt.Errorf("github: reserve: %w", err))
	}

	tok, err := g.cfg.Token(ctx)
	if err != nil {
		return refuse(req, fmt.Errorf("github: token: %w", err))
	}

	out := req.Clone(ctx)
	out.Header.Set("Authorization", "Bearer "+tok)

	resp, err := g.base.RoundTrip(out)
	if err != nil {
		return nil, fmt.Errorf("github: %w", err)
	}

	return resp, nil
}

// refuse closes a request that was refused before the transport could take ownership of its body.
func refuse(req *http.Request, err error) (*http.Response, error) {
	if req.Body != nil {
		err = errors.Join(err, req.Body.Close())
	}

	return nil, err
}

func retryable(req *http.Request, resp *http.Response) bool {
	if (req.Method != http.MethodGet && req.Method != http.MethodHead) ||
		(req.Body != nil && req.Body != http.NoBody) {
		return false
	}

	switch resp.StatusCode {
	case http.StatusBadGateway, http.StatusServiceUnavailable, http.StatusGatewayTimeout:
		return true
	default:
		return false
	}
}
