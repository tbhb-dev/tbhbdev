// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubapp_test

import (
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/auth/githubapp"
)

const (
	callback = "https://example.com/auth/callback"
	clientID = "app-id"
	secret   = "app-secret"
	verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
)

func TestAuthorizeURL(t *testing.T) {
	t.Parallel()

	client := githubapp.New(nil, clientID, secret, callback)

	redirect, err := url.Parse(client.AuthorizeURL("flow-state", verifier))
	if err != nil {
		t.Fatal(err)

		return
	}

	if redirect.Scheme != "https" || redirect.Host != "github.com" || redirect.Path != "/login/oauth/authorize" {
		t.Errorf("redirect destination = %s", redirect)
	}

	query := redirect.Query()
	if query.Get("client_id") != clientID || query.Get("redirect_uri") != callback ||
		query.Get("state") != "flow-state" ||
		query.Get("scope") != "offline_access" ||
		query.Get("code_challenge_method") != "S256" ||
		query.Get("code_challenge") != "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM" ||
		query.Has("code_verifier") {
		t.Errorf("redirect = %s", redirect)
	}
}

func TestExchangeAndRefresh(t *testing.T) {
	t.Parallel()

	now := time.Unix(1_000, 0)
	client := stubClient(func(req *http.Request) (int, string) {
		checkTokenRequest(t, req)

		if req.Form.Get("grant_type") == "refresh_token" {
			if req.Form.Get("refresh_token") != "first-refresh" || req.Form.Has("code") {
				t.Errorf("refresh form = %v", req.Form)
			}

			return http.StatusOK, `{"access_token":"second","expires_in":28800,` +
				`"refresh_token":"second-refresh","refresh_token_expires_in":3600}`
		}

		if req.Form.Get("code") != "callback-code" || req.Form.Get("code_verifier") != verifier ||
			req.Form.Get("redirect_uri") != callback || req.Form.Has("refresh_token") {
			t.Errorf("exchange form = %v", req.Form)
		}

		return http.StatusOK, `{"access_token":"first","expires_in":28800,` +
			`"refresh_token":"first-refresh","refresh_token_expires_in":3600}`
	})

	first, err := client.Exchange(t.Context(), "callback-code", verifier, callback, now)
	if err != nil {
		t.Fatal(err)
	}

	checkTokens(t, first, "first", "first-refresh", now)

	later := now.Add(time.Minute)

	second, err := client.Refresh(t.Context(), first.RefreshToken, later)
	if err != nil {
		t.Fatal(err)
	}

	checkTokens(t, second, "second", "second-refresh", later)
}

func TestSignInUserRequiresActiveMembership(t *testing.T) {
	t.Parallel()

	client := stubClient(func(req *http.Request) (int, string) {
		switch req.URL.Path {
		case "/user":
			return http.StatusOK, `{"id":41,"login":"octocat"}`
		case "/user/memberships/orgs/example":
			if req.Header.Get("Authorization") == "Bearer active-token" {
				return http.StatusOK, `{"state":"active"}`
			}

			return http.StatusOK, `{"state":"pending"}`
		default:
			t.Errorf("unexpected GitHub request: %s", req.URL)

			return http.StatusNotFound, `{}`
		}
	})

	id, login, err := client.SignInUser(t.Context(), "active-token", "example")
	if err != nil || id != 41 || login != "octocat" {
		t.Errorf("sign-in = (%d, %q, %v), want (41, octocat, nil)", id, login, err)
	}

	if _, _, err := client.SignInUser(t.Context(), "pending-token", "example"); !errors.Is(err, githubapp.ErrNotMember) {
		t.Errorf("pending membership error = %v, want %v", err, githubapp.ErrNotMember)
	}
}

func TestRefreshRejectsIncompleteTokensAndBadRefreshToken(t *testing.T) {
	t.Parallel()

	invalid := githubapp.ErrInvalidResponse
	cases := []struct {
		want error
		name string
		body string
	}{
		{invalid, "missing expires_in", `{"access_token":"a","refresh_token":"r","refresh_token_expires_in":1}`},
		{invalid, "missing refresh_token", `{"access_token":"a","expires_in":1,"refresh_token_expires_in":1}`},
		{invalid, "missing refresh_token_expires_in", `{"access_token":"a","expires_in":1,"refresh_token":"r"}`},
		{githubapp.ErrBadRefreshToken, "bad_refresh_token", `{"error":"bad_refresh_token"}`},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			client := stubClient(func(*http.Request) (int, string) { return http.StatusOK, test.body })

			_, err := client.Refresh(t.Context(), "old-refresh", time.Unix(1_000, 0))
			if !errors.Is(err, test.want) {
				t.Errorf("refresh error = %v, want %v", err, test.want)
			}
		})
	}
}

func TestRevoke(t *testing.T) {
	t.Parallel()

	client := stubClient(func(req *http.Request) (int, string) {
		username, password, ok := req.BasicAuth()
		if req.Method != http.MethodDelete || req.URL.String() != "https://api.github.com/applications/app-id/token" ||
			!ok || username != clientID || password != secret || req.Header.Get("Content-Type") != "application/json" {
			t.Errorf("revoke request = %s %s, headers %v", req.Method, req.URL, req.Header)
		}

		body, err := io.ReadAll(req.Body)
		if err != nil || string(body) != `{"access_token":"user-token"}` {
			t.Errorf("revoke body = %s, %v", body, err)
		}

		return http.StatusNoContent, ""
	})

	err := client.Revoke(t.Context(), "user-token")
	if err != nil {
		t.Fatal(err)
	}
}

type stubTransport func(*http.Request) (int, string)

func (stub stubTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	status, body := stub(req)
	if req.Body != nil {
		err := req.Body.Close()
		if err != nil {
			return nil, fmt.Errorf("close stub request body: %w", err)
		}
	}

	resp := new(http.Response)
	resp.StatusCode = status
	resp.Body = io.NopCloser(strings.NewReader(body))

	return resp, nil
}

func stubClient(stub stubTransport) *githubapp.Client {
	return githubapp.New(stub, clientID, secret, callback)
}

func checkTokenRequest(t *testing.T, req *http.Request) {
	t.Helper()

	if req.Method != http.MethodPost || req.URL.String() != "https://github.com/login/oauth/access_token" ||
		req.Header.Get("Accept") != "application/json" {
		t.Errorf("token request = %s %s, headers %v", req.Method, req.URL, req.Header)
	}

	err := req.ParseForm()
	if err != nil || req.Form.Get("client_id") != clientID || req.Form.Get("client_secret") != secret {
		t.Errorf("token form = %v, %v", req.Form, err)
	}
}

func checkTokens(t *testing.T, tokens githubapp.Tokens, access, refresh string, now time.Time) {
	t.Helper()

	if tokens.AccessToken != access || tokens.RefreshToken != refresh ||
		!tokens.AccessExpires.Equal(now.Add(8*time.Hour)) || !tokens.RefreshExpires.Equal(now.Add(time.Hour)) {
		t.Errorf("tokens = %+v", tokens)
	}
}
