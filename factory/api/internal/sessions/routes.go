// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package sessions serves the web BFF's user session routes.
package sessions

import (
	"crypto/rand"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/auth/githubapp"
	"github.com/tbhb-dev/tbhbdev/factory/auth/session"
)

type routes struct {
	db     *sql.DB
	github *githubapp.Client
	keys   session.Keys
	org    string
}

// Register configures the BFF's session routes for this environment.
func Register(mux *http.ServeMux, db *sql.DB) error {
	clientID := strings.TrimSpace(os.Getenv("TBHBDEV_API_GITHUB_CLIENT_ID"))
	org := strings.TrimSpace(os.Getenv("TBHBDEV_API_GITHUB_ORG"))
	if clientID == "" || org == "" {
		return errors.New("set TBHBDEV_API_GITHUB_CLIENT_ID and TBHBDEV_API_GITHUB_ORG")
	}
	secret, err := os.ReadFile(filepath.Clean(os.Getenv("TBHBDEV_API_GITHUB_CLIENT_SECRET_FILE")))
	if err != nil || strings.TrimSpace(string(secret)) == "" {
		return errors.New("set TBHBDEV_API_GITHUB_CLIENT_SECRET_FILE to a file holding the GitHub App secret")
	}
	keys, err := session.LoadKeys(os.Getenv("TBHBDEV_API_TOKEN_KEYS_FILE"))
	if err != nil {
		return fmt.Errorf("load TBHBDEV_API_TOKEN_KEYS_FILE: %w", err)
	}
	s := routes{db: db, github: githubapp.New(nil, clientID, strings.TrimSpace(string(secret)), ""), keys: keys, org: org}
	mux.HandleFunc("POST /v1/sessions", s.create)
	mux.HandleFunc("GET /v1/sessions/{id}", s.get)
	mux.HandleFunc("DELETE /v1/sessions/{id}", s.revoke)
	return nil
}

func (s routes) create(w http.ResponseWriter, r *http.Request) {
	var input struct {
		Provider, Code, Verifier string
		RedirectURI              string `json:"redirect_uri"`
	}
	r.Body = http.MaxBytesReader(w, r.Body, 4096)
	if json.NewDecoder(r.Body).Decode(&input) != nil || input.Provider != "github" ||
		input.Code == "" || input.Verifier == "" || input.RedirectURI == "" {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "bad_code"})
		return
	}
	ctx := r.Context()
	now := time.Now().UTC()
	tokens, err := s.github.Exchange(ctx, input.Code, input.Verifier, input.RedirectURI, now)
	switch {
	case errors.Is(err, githubapp.ErrBadCode), errors.Is(err, githubapp.ErrClientCredentials):
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	case err != nil:
		w.WriteHeader(http.StatusBadGateway)
		return
	}
	githubID, login, err := s.github.SignInUser(ctx, tokens.AccessToken, s.org)
	switch {
	case errors.Is(err, githubapp.ErrNotMember):
		w.WriteHeader(http.StatusForbidden)
		return
	case err != nil:
		w.WriteHeader(http.StatusBadGateway)
		return
	}
	var random [16]byte
	_, _ = rand.Read(random[:])
	// Set the version 4 and RFC variant bits.
	random[6] = (random[6] & 0x0f) | 0x40
	random[8] = (random[8] & 0x3f) | 0x80
	id := fmt.Sprintf("%x-%x-%x-%x-%x", random[:4], random[4:6], random[6:8], random[8:10], random[10:])
	key, access := s.keys.SealBytes([]byte(tokens.AccessToken), id+":access")
	_, refresh := s.keys.SealBytes([]byte(tokens.RefreshToken), id+":refresh")
	expires := now.Add(7 * 24 * time.Hour)
	current := user{Login: login}
	err = s.db.QueryRowContext(ctx, `
		WITH signed_in AS (
			INSERT INTO users (provider, provider_user_id, login) VALUES ('github', $1, $2)
			ON CONFLICT (provider, provider_user_id) DO UPDATE
			SET login = EXCLUDED.login, updated_at = now(), last_sign_in_at = now()
			RETURNING id
		)
		INSERT INTO user_sessions (id, user_id, expires_at, access_token_sealed, access_expires_at,
			refresh_token_sealed, refresh_expires_at, key_id)
		SELECT $3, id, $4, $5, $6, $7, $8, $9 FROM signed_in RETURNING user_id`,
		githubID, login, id, expires, access, tokens.AccessExpires, refresh, tokens.RefreshExpires, key,
	).Scan(&current.ID)
	if err != nil {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	writeJSON(w, http.StatusCreated, struct {
		ID      string    `json:"session_id"`
		User    user      `json:"user"`
		Expires time.Time `json:"expires_at"`
	}{id, current, expires})
}

type user struct {
	ID    string `json:"id"`
	Login string `json:"login"`
}

func (s routes) get(w http.ResponseWriter, r *http.Request) {
	var current user
	err := s.db.QueryRowContext(r.Context(), `
		UPDATE user_sessions s SET last_seen_at = now(), updated_at = now() FROM users u
		WHERE s.id = (CASE WHEN pg_input_is_valid($1::text, 'uuid') THEN $1::text END)::uuid
			AND s.user_id = u.id AND s.revoked_at IS NULL
			AND s.expires_at > now() AND s.last_seen_at > now() - interval '24 hours'
		RETURNING u.id, u.login`, r.PathValue("id")).Scan(&current.ID, &current.Login)
	if err != nil {
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	writeJSON(w, http.StatusOK, current)
}

func (s routes) revoke(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	var id, key string
	var access []byte
	err := s.db.QueryRowContext(ctx, `
		UPDATE user_sessions SET revoked_at = now(), updated_at = now()
		WHERE id = (CASE WHEN pg_input_is_valid($1::text, 'uuid') THEN $1::text END)::uuid AND revoked_at IS NULL
		RETURNING id, key_id, access_token_sealed`, r.PathValue("id")).Scan(&id, &key, &access)
	switch {
	case errors.Is(err, sql.ErrNoRows):
	case err != nil:
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	default:
		token, err := s.keys.OpenBytes(key, access, id+":access")
		if err != nil || s.github.Revoke(ctx, string(token)) != nil {
			slog.WarnContext(ctx, "GitHub token revocation failed")
		}
	}
	w.WriteHeader(http.StatusNoContent)
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}
