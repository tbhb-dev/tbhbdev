// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package githubrepo reads one repository through go-github from a fixed origin.
package githubrepo

import (
	"context"
	"crypto/x509"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"time"

	"github.com/google/go-github/v93/github"

	githubsupport "go.tbhb.dev/tbhbdev/factory/support/github"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/repo"
)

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
	// ErrUnpinned reports a missing certificate pool or an origin that is not an https URL.
	ErrUnpinned = errors.New("github: an https origin and a certificate pool are required")
)

// Client reads repositories from one origin with one pinned certificate pool.
type Client struct {
	api *github.Client
}

// New builds a client that sends every request to origin, trusts only pool, and
// requires reserve and token for each request. It sends each request once.
func New(
	origin string,
	pool *x509.CertPool,
	reserve func(context.Context) error,
	token func(context.Context) (string, error),
) (*Client, error) {
	base, err := url.Parse(origin)
	if err != nil || pool == nil || base.Scheme != "https" || base.Host == "" {
		return nil, fmt.Errorf("%w: %q", ErrUnpinned, origin)
	}

	// Set the fields shared by the workspace and released support module.
	var cfg githubsupport.Config

	cfg.Origin = origin
	cfg.Roots = pool
	cfg.Reserve = reserve
	cfg.Token = token
	cfg.Timeout = requestTimeout
	cfg.MaxRetries = 0

	api, err := githubsupport.New(cfg)
	if err != nil {
		return nil, fmt.Errorf("create repository client: %w", err)
	}

	return &Client{api: api}, nil
}

// Repository implements repo.Reader.
func (c *Client) Repository(ctx context.Context, owner, name string) (repo.Info, error) {
	got, resp, err := c.api.Repositories.Get(ctx, owner, name)
	if err != nil {
		return repo.Info{}, classify(resp, err)
	}

	return repo.Info{
		FullName:      got.GetFullName(),
		DefaultBranch: got.GetDefaultBranch(),
		Private:       got.GetPrivate(),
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
