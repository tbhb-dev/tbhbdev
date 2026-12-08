// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package githubrepo reads one repository through go-github from a fixed origin.
package githubrepo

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

	"github.com/google/go-github/v90/github"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/repo"
)

// DefaultOrigin is the GitHub API origin used outside tests.
const DefaultOrigin = "https://api.github.com/"

const requestTimeout = 30 * time.Second

var (
	// ErrUnauthorized reports a 401 response.
	ErrUnauthorized = errors.New("github: unauthorized")
	// ErrForbidden reports a 403 response.
	ErrForbidden = errors.New("github: forbidden")
	// ErrNotFound reports a 404 response.
	ErrNotFound = errors.New("github: repository not found")
	// ErrUnexpected reports any other non-success response, including redirects.
	ErrUnexpected = errors.New("github: unexpected response")
	// ErrMalformed reports a success response whose body is not a repository.
	ErrMalformed = errors.New("github: malformed response")
	// ErrNoPool reports a missing certificate pool.
	ErrNoPool = errors.New("github: certificate pool required")
	// ErrBadOrigin reports an origin that is not an https URL.
	ErrBadOrigin = errors.New("github: origin must be an https URL")
)

// Client reads repositories from one origin with one pinned certificate pool.
type Client struct {
	api *github.Client
}

// New builds a client that sends every request to origin, trusts only pool, and
// calls reserve and token once before each request.
func New(
	origin string,
	pool *x509.CertPool,
	reserve func(context.Context) error,
	token func(context.Context) (string, error),
) (*Client, error) {
	if pool == nil {
		return nil, ErrNoPool
	}

	base, err := url.Parse(origin)
	if err != nil || base.Scheme != "https" || base.Host == "" {
		return nil, fmt.Errorf("%w: %q", ErrBadOrigin, origin)
	}

	if !strings.HasSuffix(base.Path, "/") {
		base.Path += "/"
	}

	transport := new(http.Transport)
	transport.TLSClientConfig = new(tls.Config)
	transport.TLSClientConfig.RootCAs = pool
	transport.TLSClientConfig.MinVersion = tls.VersionTLS12

	httpClient := new(http.Client)
	httpClient.Timeout = requestTimeout
	httpClient.Transport = &policy{base: transport, reserve: reserve, token: token}
	httpClient.CheckRedirect = func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}

	root := base.String()

	api, err := github.NewClient(github.WithHTTPClient(httpClient), github.WithURLs(&root, nil))
	if err != nil {
		return nil, fmt.Errorf("github: %w", err)
	}

	return &Client{api: api}, nil
}

// Repository implements repo.Reader.
func (c *Client) Repository(ctx context.Context, owner, name string) (repo.Info, error) {
	got, resp, err := c.api.Repositories.Get(ctx, owner, name)
	if err != nil {
		return repo.Info{}, classify(resp, err)
	}

	if got.GetFullName() == "" {
		return repo.Info{}, fmt.Errorf("%w: no full_name", ErrMalformed)
	}

	return repo.Info{
		FullName:      got.GetFullName(),
		DefaultBranch: got.GetDefaultBranch(),
		Private:       got.GetPrivate(),
		Archived:      got.GetArchived(),
	}, nil
}

func classify(resp *github.Response, err error) error {
	if resp == nil || resp.Response == nil {
		return fmt.Errorf("github: request failed: %w", err)
	}

	switch resp.StatusCode {
	case http.StatusUnauthorized:
		return ErrUnauthorized
	case http.StatusForbidden:
		return ErrForbidden
	case http.StatusNotFound:
		return ErrNotFound
	case http.StatusOK:
		return fmt.Errorf("%w: %w", ErrMalformed, err)
	default:
		return fmt.Errorf("%w: status %d", ErrUnexpected, resp.StatusCode)
	}
}

// policy reserves one slot and attaches the token for each outgoing request.
type policy struct {
	base    http.RoundTripper
	reserve func(context.Context) error
	token   func(context.Context) (string, error)
}

func (p *policy) RoundTrip(req *http.Request) (*http.Response, error) {
	ctx := req.Context()

	err := ctx.Err()
	if err != nil {
		return nil, fmt.Errorf("github: %w", err)
	}

	err = p.reserve(ctx)
	if err != nil {
		return nil, fmt.Errorf("github: reserve: %w", err)
	}

	tok, err := p.token(ctx)
	if err != nil {
		return nil, fmt.Errorf("github: token: %w", err)
	}

	out := req.Clone(ctx)
	out.Header.Set("Authorization", "Bearer "+tok)

	resp, err := p.base.RoundTrip(out)
	if err != nil {
		return nil, fmt.Errorf("github: %w", err)
	}

	return resp, nil
}
