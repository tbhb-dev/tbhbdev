// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/auth/githubapp"
	"github.com/tbhb-dev/tbhbdev/factory/auth/session"
)

// Config holds what the BFF HTTP server needs. An empty Origin turns sign-in off.
type Config struct {
	Keys           session.Keys
	Upstream       string
	Token          string
	GitHubClientID string
	Origin         string
	IOS            bool
}

type signIn struct {
	Expires time.Time `json:"expires_at"`
	ID      string    `json:"session_id"`
	User    struct {
		ID    string `json:"id"`
		Login string `json:"login"`
	} `json:"user"`
}

type auth struct {
	cfg    Config
	github *githubapp.Client
	api    *http.Client
}

func newAuth(cfg Config) *auth {
	redirect := cfg.Origin + "/auth/callback/github"

	return &auth{cfg: cfg, github: githubapp.New(nil, cfg.GitHubClientID, "", redirect), api: &http.Client{Timeout: upstreamTimeout}}
}

// call sends one request to the API with the service token and returns the status and body.
func (a *auth) call(ctx context.Context, method, path string, payload any) (int, []byte) {
	var body io.Reader
	if payload != nil {
		encoded, _ := json.Marshal(payload)
		body = bytes.NewReader(encoded)
	}
	req, err := http.NewRequestWithContext(ctx, method, strings.TrimSuffix(a.cfg.Upstream, "/")+path, body)
	if err != nil {
		return http.StatusBadGateway, nil
	}
	req.Header.Set("Authorization", "Bearer "+a.cfg.Token)
	req.Header.Set("Content-Type", "application/json")
	resp, err := a.api.Do(req)
	if err != nil {
		return http.StatusBadGateway, nil
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if err != nil {
		return http.StatusBadGateway, nil
	}

	return resp.StatusCode, data
}

func (a *auth) login(w http.ResponseWriter, r *http.Request) {
	returnPath := r.URL.Query().Get("return_to")
	if !strings.HasPrefix(returnPath, "/") || strings.HasPrefix(returnPath, "//") || strings.Contains(returnPath, `\`) {
		returnPath = "/"
	}
	flow, cookie, err := session.NewFlow(a.cfg.Keys, returnPath, time.Now())
	if err != nil {
		http.Error(w, "sign-in failed", http.StatusInternalServerError)
		return
	}
	http.SetCookie(w, cookie)
	http.Redirect(w, r, a.github.AuthorizeURL(flow.State, flow.Verifier), http.StatusFound)
}

func (a *auth) callback(w http.ResponseWriter, r *http.Request) {
	flowCookie, err := r.Cookie(session.FlowCookieName)
	if err != nil {
		http.Error(w, "sign-in expired", http.StatusBadRequest)
		return
	}
	flow, err := session.OpenFlow(a.cfg.Keys, flowCookie.Value, r.URL.Query().Get("state"), time.Now())
	if err != nil {
		http.Error(w, "sign-in expired", http.StatusBadRequest)
		return
	}
	status, data := a.call(r.Context(), http.MethodPost, "/v1/sessions", map[string]string{
		"provider": "github", "code": r.URL.Query().Get("code"), "verifier": flow.Verifier,
		"redirect_uri": a.cfg.Origin + "/auth/callback/github",
	})
	var created signIn
	switch {
	case status == http.StatusForbidden:
		http.Error(w, "Your GitHub account is not allowed to sign in.", http.StatusForbidden)
		return
	case status == http.StatusBadRequest:
		http.Error(w, "sign-in failed", http.StatusBadRequest)
		return
	case (status != http.StatusCreated && status != http.StatusOK) || json.Unmarshal(data, &created) != nil:
		http.Error(w, "sign-in unavailable", http.StatusBadGateway)
		return
	}
	sealed, err := session.Seal(a.cfg.Keys, session.Session{
		Expires: created.Expires, ID: created.ID, UserID: created.User.ID, Login: created.User.Login,
	})
	if err != nil {
		http.Error(w, "sign-in failed", http.StatusInternalServerError)
		return
	}
	http.SetCookie(w, expire(session.FlowCookieName))
	http.SetCookie(w, session.Cookie(sealed, created.Expires))
	http.Redirect(w, r, flow.ReturnPath, http.StatusFound)
}

func (a *auth) logout(w http.ResponseWriter, r *http.Request) {
	if r.Header.Get("Origin") != a.cfg.Origin {
		http.Error(w, "cross-origin request", http.StatusForbidden)
		return
	}
	if current, ok := a.opened(r); ok {
		a.call(r.Context(), http.MethodDelete, "/v1/sessions/"+current.ID, nil)
	}
	http.SetCookie(w, expire(session.CookieName))
	http.Redirect(w, r, "/", http.StatusSeeOther)
}

// me answers with the signed-in user, or 401 without a live session.
func (a *auth) me(w http.ResponseWriter, r *http.Request) {
	current, ok := a.opened(r)
	if !ok {
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(struct {
		ID    string `json:"id"`
		Login string `json:"login"`
	}{current.UserID, current.Login})
}

func (a *auth) opened(r *http.Request) (session.Session, bool) {
	cookie, err := r.Cookie(session.CookieName)
	if err != nil {
		return session.Session{}, false
	}
	current, err := session.Open(a.cfg.Keys, cookie.Value, time.Now())

	return current, err == nil
}

func expire(name string) *http.Cookie {
	return &http.Cookie{Name: name, Path: "/", MaxAge: -1, Secure: true, HttpOnly: true, SameSite: http.SameSiteLaxMode}
}
