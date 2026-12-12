// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package githubapp runs the GitHub App OAuth flow for user tokens.
package githubapp

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json/v2"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/google/go-github/v93/github"
)

const (
	loginURL         = "https://github.com/login/oauth/"
	apiURL           = "https://api.github.com"
	requestTimeout   = 30 * time.Second
	maxTokenResponse = 1 << 20
	maxLifetime      = math.MaxInt64 / int64(time.Second)
	refreshTokenKey  = "refresh_token"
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

// ErrBadCode reports that GitHub rejected the authorization code.
var ErrBadCode = errors.New("github app: bad_verification_code")

// ErrClientCredentials reports that GitHub rejected the App credentials.
var ErrClientCredentials = errors.New("github app: incorrect_client_credentials")

// ErrNotMember indicates GitHub did not confirm active organization membership.
var ErrNotMember = errors.New("github app: no active membership")

// Exchange trades the callback code and its PKCE verifier for a token pair.
func (c *Client) Exchange(ctx context.Context, code, verifier string, now time.Time) (Tokens, error) {
	return c.requestTokens(ctx, url.Values{
		"code":          {code},
		"code_verifier": {verifier},
		"redirect_uri":  {c.redirectURI},
	}, now)
}

// Identity reads the token owner's profile and checks their organization membership.
func (c *Client) Identity(ctx context.Context, accessToken, org string) (int64, string, error) {
	client, err := github.NewClient(github.WithHTTPClient(c.http), github.WithAuthToken(accessToken))
	if err != nil {
		return 0, "", ErrInvalidResponse
	}

	user, response, err := client.Users.Get(ctx, "")
	if err != nil || response == nil || response.StatusCode != http.StatusOK || user.GetID() <= 0 ||
		user.GetLogin() == "" {
		return 0, "", ErrInvalidResponse
	}

	membership, response, err := client.Organizations.GetOrgMembership(ctx, "", url.PathEscape(org))
	if err != nil || response == nil || response.StatusCode != http.StatusOK || membership.GetState() != "active" {
		return 0, "", ErrNotMember
	}

	return user.GetID(), user.GetLogin(), nil
}

// Refresh trades the current refresh token for a new pair. Store both returned
// tokens together, since GitHub rotates the refresh token on every successful use.
func (c *Client) Refresh(ctx context.Context, refreshToken string, now time.Time) (Tokens, error) {
	return c.requestTokens(ctx, url.Values{
		"grant_type":    {refreshTokenKey},
		refreshTokenKey: {refreshToken},
	}, now)
}

// Revoke deletes one user access token using the GitHub App credentials.
func (c *Client) Revoke(ctx context.Context, accessToken string) error {
	body, err := json.Marshal(map[string]string{"access_token": accessToken})
	if err != nil {
		return fmt.Errorf("encode GitHub token deletion: %w", err)
	}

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

	closeErr := resp.Body.Close()

	if resp.StatusCode != http.StatusNoContent {
		return errors.Join(fmt.Errorf("%w: HTTP %d", errRevoke, resp.StatusCode), closeErr)
	}

	return nil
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

	var reply Tokens

	var replyError string

	var accessSeconds, refreshSeconds int64

	// The decoder reuses these typed destinations for the matching GitHub fields.
	err = json.UnmarshalRead(io.LimitReader(resp.Body, maxTokenResponse), &map[string]any{
		"access_token":             &reply.AccessToken,
		refreshTokenKey:            &reply.RefreshToken,
		"error":                    &replyError,
		"expires_in":               &accessSeconds,
		"refresh_token_expires_in": &refreshSeconds,
	})
	closeErr := resp.Body.Close()

	known := map[string]error{
		"bad_refresh_token":            ErrBadRefreshToken,
		"bad_verification_code":        ErrBadCode,
		"incorrect_client_credentials": ErrClientCredentials,
	}[replyError]
	if err == nil && known != nil {
		return Tokens{}, known
	}

	if resp.StatusCode != http.StatusOK || err != nil || replyError != "" ||
		reply.AccessToken == "" || reply.RefreshToken == "" || accessSeconds <= 0 || accessSeconds > maxLifetime ||
		refreshSeconds <= 0 || refreshSeconds > maxLifetime {
		return Tokens{}, errors.Join(fmt.Errorf("%w: HTTP %d", ErrInvalidResponse, resp.StatusCode), closeErr)
	}

	reply.AccessExpires = now.Add(time.Duration(accessSeconds) * time.Second)
	reply.RefreshExpires = now.Add(time.Duration(refreshSeconds) * time.Second)

	return reply, nil
}
