// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package githubcontent writes GitHub issues through go-github from a fixed origin. It sets up its
// client the way githubrepo does: a pinned certificate pool, one origin, and a quota slot and a
// token for each request.
package githubcontent

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/x509"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/google/go-github/v93/github"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	githubsupport "go.tbhb.dev/tbhbdev/factory/support/github"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

const requestTimeout = 30 * time.Second

// ErrUnpinned reports a missing certificate pool.
var ErrUnpinned = errors.New("githubcontent: an https origin and a certificate pool are required")

// ErrRefused is the cause of an auth refusal: GitHub did not accept the credentials.
var ErrRefused = errors.New("githubcontent: credentials refused")

// ErrMoved is the cause of a stale refusal: the issue is no longer the one the caller read.
var ErrMoved = errors.New("githubcontent: the live issue is not the one the caller read")

// Client reads and writes issues on one origin.
type Client struct {
	api *github.Client
}

// New builds a client that sends every request to origin, trusts only pool, and requires reserve
// and token for each request. It sends each request once.
func New(
	origin string,
	pool *x509.CertPool,
	reserve func(context.Context) error,
	token func(context.Context) (string, error),
) (*Client, error) {
	if pool == nil {
		return nil, ErrUnpinned
	}

	var cfg githubsupport.Config

	cfg.Origin = origin
	cfg.Roots = pool
	cfg.Reserve = reserve
	cfg.Token = token
	cfg.Timeout = requestTimeout
	cfg.MaxRetries = 0

	api, err := githubsupport.New(cfg)
	if err != nil {
		return nil, fmt.Errorf("create content client: %w", err)
	}

	return &Client{api: api}, nil
}

// liveIssue is the part of an issue the precondition reads. Version is not a go-github field.
type liveIssue struct {
	Title   string `json:"title"`
	Body    string `json:"body"`
	State   string `json:"state"`
	Labels  []struct{ Name string }
	Version int64 `json:"version"`
}

func (i liveIssue) snapshot() [32]byte {
	names := make([]string, 0, len(i.Labels))
	for _, label := range i.Labels {
		names = append(names, label.Name)
	}

	slices.Sort(names)

	return sha256.Sum256([]byte(strings.Join([]string{i.Title, i.Body, i.State, strings.Join(names, ",")}, "\x00")))
}

// Target implements contentports.Transport. A missing issue is a Target that does not exist.
func (c *Client) Target(ctx context.Context, ref contentports.Ref) (contentports.Target, error) {
	repository, resp, err := c.api.Repositories.Get(ctx, ref.Owner, ref.Repo)
	if err != nil {
		return contentports.Target{}, classify(resp, err)
	}

	var found contentports.Target

	found.Private = repository.GetPrivate()

	if ref.Number == 0 {
		return found, nil
	}

	live, resp, err := c.read(ctx, ref)
	if resp != nil && resp.StatusCode == http.StatusNotFound {
		return found, nil
	} else if err != nil {
		return contentports.Target{}, err
	}

	found.Exists, found.Version, found.Snapshot = true, live.Version, live.snapshot()

	return found, nil
}

// Courier sends sealed issues through a Client. It implements write.Courier, which the client
// cannot do itself because its own Write takes a Payload.
type Courier struct {
	Client *Client
}

// Write sends a sealed issue. The issue's title is the first level-1 heading of the sealed body,
// and the rest of the body is the issue text. It returns the number of the created or updated
// issue.
func (c Courier) Write(ctx context.Context, sealed write.Sealed, _ write.ApplyOptions) (int, error) {
	result, err := c.Client.Write(ctx, payloadOf(sealed))
	if err != nil {
		return 0, err
	}

	return result.Number, nil
}

func payloadOf(sealed write.Sealed) contentports.Payload {
	body := sealed.Body()

	if sealed.Title() != "" {
		_, rest, _ := bytes.Cut(body, []byte("\n"))
		body = bytes.TrimLeft(rest, "\r\n")
	}

	reference := sealed.Ref()

	return contentports.Payload{
		Title: sealed.Title(),
		Body:  string(body),
		Ref:   contentports.Ref{Owner: reference.Repo.Owner, Repo: reference.Repo.Name, Number: reference.Number},
		Seen:  sealed.Seen(),
	}
}

// Write implements contentports.Transport. An update reads the issue again first and refuses when
// it no longer matches payload.Seen.
func (c *Client) Write(ctx context.Context, payload contentports.Payload) (contentports.Result, error) {
	ref := payload.Ref

	var (
		issue *github.Issue
		resp  *github.Response
		err   error
	)

	if ref.Number == 0 {
		var request github.CreateIssueRequest

		request.Title, request.Body = payload.Title, &payload.Body
		issue, resp, err = c.api.Issues.Create(ctx, ref.Owner, ref.Repo, request)
	} else {
		live, _, readErr := c.read(ctx, ref)
		if readErr != nil {
			return contentports.Result{}, readErr
		}

		if live.snapshot() != payload.Seen {
			return contentports.Result{}, &contentports.Error{Code: contentports.CodeStale, Cause: ErrMoved}
		}

		var request github.UpdateIssueRequest

		request.Title, request.Body = &payload.Title, &payload.Body
		issue, resp, err = c.api.Issues.Update(ctx, ref.Owner, ref.Repo, ref.Number, request)
	}

	if err != nil {
		return contentports.Result{}, classify(resp, err)
	}

	return contentports.Result{Number: issue.GetNumber()}, nil
}

func (c *Client) read(ctx context.Context, ref contentports.Ref) (liveIssue, *github.Response, error) {
	path := fmt.Sprintf("repos/%s/%s/issues/%d", ref.Owner, ref.Repo, ref.Number)

	req, err := c.api.NewRequest(ctx, http.MethodGet, path, nil)
	if err != nil {
		return liveIssue{}, nil, &contentports.Error{Code: contentports.CodeTool, Cause: err}
	}

	var live liveIssue

	resp, err := c.api.Do(req, &live)
	if err != nil {
		return liveIssue{}, resp, classify(resp, err)
	}

	return live, resp, nil
}

// classify turns a failed response into the content error that carries its code.
func classify(resp *github.Response, err error) error {
	if resp != nil && resp.Response != nil &&
		(resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden) {
		return &contentports.Error{
			Code:  contentports.CodeAuth,
			Cause: fmt.Errorf("%w: status %d", ErrRefused, resp.StatusCode),
		}
	}

	return &contentports.Error{Code: contentports.CodeTool, Cause: err}
}
