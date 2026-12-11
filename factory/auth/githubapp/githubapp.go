// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package githubapp runs the GitHub App OAuth flow for user tokens.
package githubapp

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"strings"
	"time"
)

const (
	loginURL         = "https://github.com/login/oauth/"
	apiURL           = "https://api.github.com"
	requestTimeout   = 30 * time.Second
	maxTokenResponse = 1 << 20
	maxLifetime      = math.MaxInt64 / int64(time.Second)
)

// ErrBadRefreshToken indicates GitHub rejected a refresh token and sign-in is needed.
var ErrBadRefreshToken = errors.New("github app: bad_refresh_token")

// ErrInvalidResponse indicates GitHub failed to return a complete token pair.
var ErrInvalidResponse = errors.New("github app: invalid token response")

var errRevoke = errors.New("github app: token deletion failed")

// Client manages user tokens for one GitHub App.
type Client struct {
	http         *http.Client
	clientID     string
	clientSecret string
	redirectURI  string
}

// New configures a client for one registered callback URL. Nil uses the default
// HTTP transport. The client never follows HTTP redirects.
func New(transport http.RoundTripper, clientID, clientSecret, redirectURI string) *Client {
	client := new(http.Client)
	client.Transport = transport
	client.Timeout = requestTimeout
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }

	return &Client{http: client, clientID: clientID, clientSecret: clientSecret, redirectURI: redirectURI}
}

// AuthorizeURL builds the sign-in redirect for a pending browser flow.
func (c *Client) AuthorizeURL(state, verifier string) string {
	digest := sha256.Sum256([]byte(verifier))
	query := url.Values{
		"client_id":             {c.clientID},
		"redirect_uri":          {c.redirectURI},
		"scope":                 {"offline_access"},
		"state":                 {state},
		"code_challenge":        {base64.RawURLEncoding.EncodeToString(digest[:])},
		"code_challenge_method": {"S256"},
	}

	return loginURL + "authorize?" + query.Encode()
}

// Tokens holds the user access and refresh tokens and their expiry times.
type Tokens struct {
	AccessExpires  time.Time
	RefreshExpires time.Time
	AccessToken    string
	RefreshToken   string
}

// Exchange trades the callback code and its PKCE verifier for a token pair.
func (c *Client) Exchange(ctx context.Context, code, verifier string, now time.Time) (Tokens, error) {
	return c.requestTokens(ctx, url.Values{
		"code":          {code},
		"code_verifier": {verifier},
		"redirect_uri":  {c.redirectURI},
	}, now)
}

// Refresh trades the current refresh token for a new pair. Store both returned
// tokens together, since GitHub rotates the refresh token on every successful use.
func (c *Client) Refresh(ctx context.Context, refreshToken string, now time.Time) (Tokens, error) {
	return c.requestTokens(ctx, url.Values{
		"grant_type":    {"refresh_token"},
		"refresh_token": {refreshToken},
	}, now)
}

// Revoke deletes one user access token using the GitHub App credentials.
func (c *Client) Revoke(ctx context.Context, accessToken string) error {
	//nolint:errcheck,errchkjson // String maps always encode.
	body, _ := json.Marshal(map[string]string{"access_token": accessToken})

	endpoint := apiURL + "/applications/" + url.PathEscape(c.clientID) + "/token"

	req, err := http.NewRequestWithContext(ctx, http.MethodDelete, endpoint, bytes.NewReader(body))
	if err != nil {
		return fmt.Errorf("build GitHub token deletion: %w", err)
	}

	req.SetBasicAuth(c.clientID, c.clientSecret)
	req.Header.Set("Accept", "application/vnd.github+json")
	req.Header.Set("Content-Type", "application/json")

	resp, err := c.http.Do(req)
	if err != nil {
		return fmt.Errorf("delete GitHub token: %w", err)
	}
	defer resp.Body.Close() //nolint:errcheck // A close error cannot change the deletion status.

	if resp.StatusCode != http.StatusNoContent {
		return fmt.Errorf("%w: HTTP %d", errRevoke, resp.StatusCode)
	}

	return nil
}

//nolint:tagliatelle // GitHub defines these JSON field names.
type tokenResponse struct {
	AccessToken           string `json:"access_token"`
	RefreshToken          string `json:"refresh_token"`
	Error                 string `json:"error"`
	ExpiresIn             int64  `json:"expires_in"`
	RefreshTokenExpiresIn int64  `json:"refresh_token_expires_in"`
}

func (c *Client) requestTokens(ctx context.Context, form url.Values, now time.Time) (Tokens, error) {
	form.Set("client_id", c.clientID)
	form.Set("client_secret", c.clientSecret)

	formBody := strings.NewReader(form.Encode())

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, loginURL+"access_token", formBody)
	if err != nil {
		return Tokens{}, fmt.Errorf("build GitHub token request: %w", err)
	}

	req.Header.Set("Accept", "application/json")
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")

	resp, err := c.http.Do(req)
	if err != nil {
		return Tokens{}, fmt.Errorf("request GitHub tokens: %w", err)
	}
	defer resp.Body.Close() //nolint:errcheck // A close error cannot invalidate a decoded token pair.

	var reply tokenResponse

	err = json.NewDecoder(io.LimitReader(resp.Body, maxTokenResponse)).Decode(&reply)
	if err == nil && reply.Error == "bad_refresh_token" {
		return Tokens{}, ErrBadRefreshToken
	}

	if resp.StatusCode != http.StatusOK || err != nil || reply.Error != "" ||
		reply.AccessToken == "" || reply.RefreshToken == "" || reply.ExpiresIn <= 0 || reply.ExpiresIn > maxLifetime ||
		reply.RefreshTokenExpiresIn <= 0 || reply.RefreshTokenExpiresIn > maxLifetime {
		return Tokens{}, fmt.Errorf("%w: HTTP %d", ErrInvalidResponse, resp.StatusCode)
	}

	return Tokens{
		AccessToken:    reply.AccessToken,
		RefreshToken:   reply.RefreshToken,
		AccessExpires:  now.Add(time.Duration(reply.ExpiresIn) * time.Second),
		RefreshExpires: now.Add(time.Duration(reply.RefreshTokenExpiresIn) * time.Second),
	}, nil
}
