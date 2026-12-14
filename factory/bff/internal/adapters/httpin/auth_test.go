// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/auth/session"
)

const (
	webOrigin  = "https://factory.example"
	serviceKey = "Bearer service-token"
	signInJSON = `{"session_id":"s1","user":{"id":"u1","login":"octocat"},"expires_at":"2999-01-01T00:00:00Z"}`
)

// stubAPI answers the exchange and revoke calls; "member" signs in and "outsider" is refused.
func stubAPI(t *testing.T, revoked *atomic.Bool) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != serviceKey {
			t.Errorf("API request %s sent Authorization %q", r.URL.Path, r.Header.Get("Authorization"))
		}
		w.Header().Set("Content-Type", "application/json")
		switch r.Method + " " + r.URL.Path {
		case "POST /v1/sessions":
			var body struct {
				Provider, Code, Verifier string
				RedirectURI              string `json:"redirect_uri"`
			}
			_ = json.NewDecoder(r.Body).Decode(&body)
			if body.Provider != "github" || body.Verifier == "" || body.RedirectURI != webOrigin+"/auth/callback/github" {
				t.Errorf("exchange body = %+v", body)
			}
			if body.Code == "outsider" {
				w.Header().Set("X-Upstream-Token", serviceKey)
				w.WriteHeader(http.StatusForbidden)
				_, _ = io.WriteString(w, serviceKey)
				return
			}
			w.WriteHeader(http.StatusCreated)
			_, _ = io.WriteString(w, signInJSON)
		case "DELETE /v1/sessions/s1":
			revoked.Store(true)
			w.WriteHeader(http.StatusNoContent)
		}
	}))
	t.Cleanup(server.Close)

	return server
}

func testConfig(t *testing.T, upstream string) Config {
	t.Helper()
	path := filepath.Join(t.TempDir(), "keys")
	if err := os.WriteFile(path, []byte("k1:"+strings.Repeat("ab", 32)+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	keys, err := session.LoadKeys(path)
	if err != nil {
		t.Fatal(err)
	}

	return Config{Upstream: upstream, Keys: keys, Token: "service-token", GitHubClientID: "client-id", Origin: webOrigin}
}

func do(h http.Handler, method, target, origin string, cookies ...*http.Cookie) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, target, nil)
	if origin != "" {
		req.Header.Set("Origin", origin)
	}
	for _, c := range cookies {
		req.AddCookie(c)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)

	return rec
}

func cookieNamed(t *testing.T, rec *httptest.ResponseRecorder, name string) *http.Cookie {
	t.Helper()
	for _, c := range rec.Result().Cookies() {
		if c.Name == name {
			return c
		}
	}
	t.Fatalf("no %s cookie in %v", name, rec.Header()["Set-Cookie"])

	return new(http.Cookie)
}

// startFlow runs login and returns the redirect to GitHub and the flow cookie.
func startFlow(t *testing.T, h http.Handler, returnTo string) (url.URL, *http.Cookie) {
	t.Helper()
	rec := do(h, http.MethodGet, "/auth/login/github?return_to="+url.QueryEscape(returnTo), "")
	if rec.Code != http.StatusFound {
		t.Fatalf("login status = %d, want 302", rec.Code)
	}
	location, err := url.Parse(rec.Header().Get("Location"))
	if err != nil || location == nil {
		t.Fatal(err)

		return url.URL{}, new(http.Cookie)
	}

	return *location, cookieNamed(t, rec, session.FlowCookieName)
}

func TestLoginRedirectsToGitHub(t *testing.T) {
	var revoked atomic.Bool
	h := handler(t.Context(), testConfig(t, stubAPI(t, &revoked).URL))

	location, flow := startFlow(t, h, "/runs")
	query := location.Query()
	if location.Host != "github.com" || location.Path != "/login/oauth/authorize" {
		t.Errorf("redirect = %s, want GitHub authorize", location.String())
	}
	if query.Get("state") == "" || query.Get("code_challenge") == "" || query.Get("code_challenge_method") != "S256" ||
		query.Get("client_id") != "client-id" || query.Get("redirect_uri") != webOrigin+"/auth/callback/github" {
		t.Errorf("authorize query = %v", query)
	}
	if !flow.Secure || !flow.HttpOnly || flow.SameSite != http.SameSiteLaxMode {
		t.Errorf("flow cookie = %+v, want Secure, HttpOnly, SameSite=Lax", flow)
	}

	if rec := do(h, http.MethodGet, "/auth/callback/gitlab", ""); rec.Code != http.StatusNotFound {
		t.Errorf("unknown provider = %d, want 404", rec.Code)
	}
}

func TestCallbackRefusesBadState(t *testing.T) {
	var revoked atomic.Bool
	h := handler(t.Context(), testConfig(t, stubAPI(t, &revoked).URL))
	location, flow := startFlow(t, h, "/")

	for name, tc := range map[string]struct {
		target  string
		cookies []*http.Cookie
	}{
		"missing flow cookie": {"/auth/callback/github?code=member&state=" + location.Query().Get("state"), nil},
		"mismatched state":    {"/auth/callback/github?code=member&state=other", []*http.Cookie{flow}},
	} {
		if rec := do(h, http.MethodGet, tc.target, "", tc.cookies...); rec.Code != http.StatusBadRequest {
			t.Errorf("%s: status = %d, want 400", name, rec.Code)
		}
	}
}

func TestSignInAndLogout(t *testing.T) {
	var revoked atomic.Bool
	h := handler(t.Context(), testConfig(t, stubAPI(t, &revoked).URL))

	// A good callback sets the session cookie and returns to the start page.
	location, flow := startFlow(t, h, "/runs")
	rec := do(h, http.MethodGet, "/auth/callback/github?code=member&state="+location.Query().Get("state"), "", flow)
	if rec.Code != http.StatusFound || rec.Header().Get("Location") != "/runs" {
		t.Fatalf("callback = %d to %q, want 302 to /runs", rec.Code, rec.Header().Get("Location"))
	}
	if got := rec.Header().Get("Cache-Control"); got != "no-store" {
		t.Errorf("callback Cache-Control = %q, want no-store", got)
	}
	var sessionSet string
	for _, header := range rec.Header()["Set-Cookie"] {
		if strings.HasPrefix(header, session.CookieName+"=") {
			sessionSet = header
		}
	}
	if _, err := session.ParseSetCookie(sessionSet); err != nil {
		t.Fatalf("session cookie %q: %v", sessionSet, err)
	}
	signedIn := cookieNamed(t, rec, session.CookieName)

	// The signed-in user is readable; a request without the cookie is refused.
	if rec = do(h, http.MethodGet, "/api/v1/me", "", signedIn); rec.Code != http.StatusOK || strings.TrimSpace(rec.Body.String()) != `{"id":"u1","login":"octocat"}` {
		t.Errorf("GET /api/v1/me = %d %q, want 200 with the user", rec.Code, rec.Body.String())
	}
	if rec = do(h, http.MethodGet, "/api/v1/me", ""); rec.Code != http.StatusUnauthorized {
		t.Errorf("GET /api/v1/me without a session = %d, want 401", rec.Code)
	}

	// Logout takes only POST, revokes the session and clears the cookie.
	if rec = do(h, http.MethodGet, "/auth/logout", "", signedIn); rec.Code != http.StatusMethodNotAllowed || revoked.Load() {
		t.Errorf("GET /auth/logout = %d, revoked %v, want 405 and a live session", rec.Code, revoked.Load())
	}
	if rec = do(h, http.MethodPost, "/auth/logout", "https://evil.example", signedIn); rec.Code != http.StatusForbidden || revoked.Load() {
		t.Errorf("cross-origin logout = %d, revoked %v, want 403 and a live session", rec.Code, revoked.Load())
	}
	rec = do(h, http.MethodPost, "/auth/logout", webOrigin, signedIn)
	if rec.Code != http.StatusSeeOther || rec.Header().Get("Location") != "/" || !revoked.Load() || cookieNamed(t, rec, session.CookieName).MaxAge >= 0 {
		t.Errorf("logout = %d to %q, revoked %v, cookie %v", rec.Code, rec.Header().Get("Location"), revoked.Load(), rec.Header()["Set-Cookie"])
	}
}

func TestExpiredSessionFails(t *testing.T) {
	var revoked atomic.Bool
	cfg := testConfig(t, stubAPI(t, &revoked).URL)
	h := handler(t.Context(), cfg)

	past := time.Now().Add(-time.Minute)
	sealed, err := session.Seal(cfg.Keys, session.Session{
		Expires: past, ID: "s1", UserID: "u1", Login: "octocat",
	})
	if err != nil {
		t.Fatal(err)
	}
	expired := session.Cookie(sealed, past)

	if rec := do(h, http.MethodGet, "/api/v1/me", "", expired); rec.Code != http.StatusUnauthorized || rec.Body.Len() != 0 {
		t.Errorf("GET /api/v1/me with expired session = %d %q, want 401 with empty body", rec.Code, rec.Body.String())
	}
	rec := do(h, http.MethodPost, "/auth/logout", webOrigin, expired)
	if rec.Code != http.StatusSeeOther || revoked.Load() || cookieNamed(t, rec, session.CookieName).MaxAge >= 0 {
		t.Errorf("logout with expired session = %d, revoked %v, cookie %v", rec.Code, revoked.Load(), rec.Header()["Set-Cookie"])
	}
}

func TestCallbackFilters(t *testing.T) {
	var revoked atomic.Bool
	h := handler(t.Context(), testConfig(t, stubAPI(t, &revoked).URL))

	// A non-member gets 403 and no session.
	location, flow := startFlow(t, h, "/")
	rec := do(h, http.MethodGet, "/auth/callback/github?code=outsider&state="+location.Query().Get("state"), "", flow)
	if rec.Code != http.StatusForbidden || strings.Contains(strings.Join(rec.Header()["Set-Cookie"], ";"), session.CookieName+"=") {
		t.Errorf("non-member callback = %d with cookies %v, want 403 and no session", rec.Code, rec.Header()["Set-Cookie"])
	}
	if got := rec.Header().Get("Cache-Control"); got != "no-store" {
		t.Errorf("non-member Cache-Control = %q, want no-store", got)
	}
	if strings.Contains(rec.Body.String(), serviceKey) || rec.Header().Get("X-Upstream-Token") != "" {
		t.Error("non-member callback exposed the upstream token")
	}

	// A return path to another site becomes the home page.
	for _, foreign := range []string{"//evil.example", "https://evil.example"} {
		location, flow = startFlow(t, h, foreign)
		rec = do(h, http.MethodGet, "/auth/callback/github?code=member&state="+location.Query().Get("state"), "", flow)
		if rec.Code != http.StatusFound || rec.Header().Get("Location") != "/" {
			t.Errorf("return_to %q = %d to %q, want 302 to /", foreign, rec.Code, rec.Header().Get("Location"))
		}
	}
}

func TestCallbackCancelsUpstreamWithinResponseBudget(t *testing.T) {
	canceled := make(chan struct{})
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusCreated)
		_, _ = io.WriteString(w, signInJSON)
		_ = http.NewResponseController(w).Flush()
		select {
		case <-r.Context().Done():
			close(canceled)
		case <-t.Context().Done():
		}
	}))
	t.Cleanup(upstream.Close)
	h := handler(t.Context(), testConfig(t, upstream.URL))
	location, flow := startFlow(t, h, "/")

	start := time.Now()
	rec := do(h, http.MethodGet, "/auth/callback/github?code=member&state="+location.Query().Get("state"), "", flow)
	if elapsed := time.Since(start); elapsed >= 5*time.Second {
		t.Errorf("callback took %s, want a response within 5s", elapsed)
	}
	if rec.Code != http.StatusBadGateway || len(rec.Result().Cookies()) != 0 {
		t.Errorf("callback = %d with %d cookies, want 502 and no cookies", rec.Code, len(rec.Result().Cookies()))
	}
	if got := rec.Header().Get("Cache-Control"); got != "no-store" {
		t.Errorf("Cache-Control = %q, want no-store", got)
	}
	select {
	case <-canceled:
	case <-time.After(2 * time.Second):
		t.Error("upstream request was not canceled")
	}
}

func TestSignInOffAnswers404(t *testing.T) {
	cfg := testConfig(t, "http://127.0.0.1:0")
	cfg.Origin = ""
	h := handler(t.Context(), cfg)
	for _, tc := range []struct{ method, target string }{
		{http.MethodGet, "/auth/login/github"},
		{http.MethodGet, "/auth/callback/github"},
		{http.MethodPost, "/auth/logout"},
	} {
		rec := do(h, tc.method, tc.target, "")
		if rec.Code != http.StatusNotFound {
			t.Errorf("%s %s = %d, want 404", tc.method, tc.target, rec.Code)
		}
		if got := rec.Header().Get("Cache-Control"); got != "no-store" {
			t.Errorf("%s %s Cache-Control = %q, want no-store", tc.method, tc.target, got)
		}
	}
	if rec := do(h, http.MethodGet, "/healthz", ""); rec.Code != http.StatusOK {
		t.Errorf("/healthz = %d, want 200", rec.Code)
	}
}
