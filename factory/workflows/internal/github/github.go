// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package github is the GitHub App client of the PR activities: review, enqueue and merge.
package github

import (
	"bytes"
	"context"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"time"
)

var (
	// ErrStatus marks a reply with a non-success HTTP status.
	ErrStatus = errors.New("unexpected status")
	// ErrDecode marks a reply that is not the expected JSON.
	ErrDecode = errors.New("decode reply")
	// ErrEnqueue marks a merge queue refusal reported by GraphQL.
	ErrEnqueue = errors.New("enqueue refused")
)

const (
	maxReplyBytes = 1 << 20
	jwtLifetime   = 9 * time.Minute
	jwtSkew       = time.Minute
	enqueueQuery  = "mutation($id: ID!) { enqueuePullRequest(input: {pullRequestId: $id}) { clientMutationId } }"
)

// TokenSource returns the bearer token for one request.
type TokenSource func(ctx context.Context) (string, error)

// Client calls the GitHub REST and GraphQL APIs as a GitHub App installation.
type Client struct {
	http  *http.Client
	token TokenSource
	base  string
}

// New returns a client for the API at base that authenticates each call with token.
func New(base string, httpClient *http.Client, token TokenSource) *Client {
	return &Client{http: httpClient, token: token, base: base}
}

// Review posts a review with the event (APPROVE, REQUEST_CHANGES or COMMENT) and body on a pull request.
func (c *Client) Review(ctx context.Context, repo string, number int, event, body string) error {
	path := fmt.Sprintf("/repos/%s/pulls/%d/reviews", repo, number)

	return c.do(ctx, http.MethodPost, path, map[string]string{"event": event, "body": body}, nil)
}

// Merge merges a pull request with the method (merge, squash or rebase).
func (c *Client) Merge(ctx context.Context, repo string, number int, method string) error {
	path := fmt.Sprintf("/repos/%s/pulls/%d/merge", repo, number)

	return c.do(ctx, http.MethodPut, path, map[string]string{"merge_method": method}, nil)
}

// Enqueue adds a pull request to the merge queue.
func (c *Client) Enqueue(ctx context.Context, repo string, number int) error {
	var pull map[string]any

	err := c.do(ctx, http.MethodGet, fmt.Sprintf("/repos/%s/pulls/%d", repo, number), nil, &pull)
	if err != nil {
		return err
	}

	nodeID, ok := pull["node_id"].(string)
	if !ok || nodeID == "" {
		return fmt.Errorf("%w: %s#%d: no node_id in the pull request", ErrDecode, repo, number)
	}

	request := map[string]any{"query": enqueueQuery, "variables": map[string]string{"id": nodeID}}

	var reply struct {
		Errors []struct {
			Message string `json:"message"`
		} `json:"errors"`
	}

	err = c.do(ctx, http.MethodPost, "/graphql", request, &reply)
	if err != nil {
		return err
	}

	if len(reply.Errors) > 0 {
		return fmt.Errorf("%w: %s#%d: %s", ErrEnqueue, repo, number, reply.Errors[0].Message)
	}

	return nil
}

// AppToken returns a token source that signs an app JSON Web Token with key and exchanges it for
// an installation token.
func AppToken(base string, httpClient *http.Client, appID string, installation int, key *rsa.PrivateKey) TokenSource {
	exchange := New(base, httpClient, nil)

	return func(ctx context.Context) (string, error) {
		signed, err := signJWT(appID, key, time.Now())
		if err != nil {
			return "", err
		}

		var reply struct {
			Token string `json:"token"`
		}

		path := fmt.Sprintf("/app/installations/%d/access_tokens", installation)

		err = exchange.send(ctx, http.MethodPost, path, signed, nil, &reply)
		if err != nil {
			return "", err
		}

		return reply.Token, nil
	}
}

func signJWT(issuer string, key *rsa.PrivateKey, now time.Time) (string, error) {
	enc := base64.RawURLEncoding

	claims, err := json.Marshal(map[string]any{
		"iss": issuer,
		"iat": now.Add(-jwtSkew).Unix(),
		"exp": now.Add(jwtLifetime).Unix(),
	})
	if err != nil {
		return "", fmt.Errorf("encode claims: %w", err)
	}

	signing := enc.EncodeToString([]byte(`{"alg":"RS256","typ":"JWT"}`)) + "." + enc.EncodeToString(claims)
	sum := sha256.Sum256([]byte(signing))

	sig, err := rsa.SignPKCS1v15(rand.Reader, key, crypto.SHA256, sum[:])
	if err != nil {
		return "", fmt.Errorf("sign app token: %w", err)
	}

	return signing + "." + enc.EncodeToString(sig), nil
}

func (c *Client) do(ctx context.Context, method, path string, payload, out any) error {
	token, err := c.token(ctx)
	if err != nil {
		return fmt.Errorf("token for %s %s: %w", method, path, err)
	}

	return c.send(ctx, method, path, token, payload, out)
}

func (c *Client) send(ctx context.Context, method, path, token string, payload, out any) error {
	var body io.Reader

	if payload != nil {
		raw, err := json.Marshal(payload)
		if err != nil {
			return fmt.Errorf("encode %s %s: %w", method, path, err)
		}

		body = bytes.NewReader(raw)
	}

	req, err := http.NewRequestWithContext(ctx, method, c.base+path, body)
	if err != nil {
		return fmt.Errorf("build %s %s: %w", method, path, err)
	}

	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Accept", "application/vnd.github+json")

	resp, err := c.http.Do(req)
	if err != nil {
		return fmt.Errorf("%s %s: %w", method, path, err)
	}

	defer func() { _ = resp.Body.Close() }()

	reply, err := io.ReadAll(io.LimitReader(resp.Body, maxReplyBytes))
	if err != nil {
		return fmt.Errorf("read %s %s: %w", method, path, err)
	}

	if resp.StatusCode >= http.StatusMultipleChoices {
		return fmt.Errorf("%w: %s %s: %d %s", ErrStatus, method, path, resp.StatusCode, bytes.TrimSpace(reply))
	}

	if out == nil {
		return nil
	}

	err = json.Unmarshal(reply, out)
	if err != nil {
		return fmt.Errorf("%w: %s %s: %w", ErrDecode, method, path, err)
	}

	return nil
}
