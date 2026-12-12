// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"strconv"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/auth/githubapp"
	"github.com/tbhb-dev/tbhbdev/factory/auth/session"

	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/database"
)

// SignIn holds the server's GitHub App settings and token sealing keys.
type SignIn struct {
	ClientID, ClientSecret, Org string
	Keys                        session.Keys
}

type sessionStore interface {
	SaveSession(context.Context, database.NewSession) (string, error)
	GetSession(context.Context, string) (database.SessionUser, error)
	RevokeSession(context.Context, string) (string, string, []byte, error)
}

func (a api) CreateSession(w http.ResponseWriter, r *http.Request) {
	var input struct {
		Provider string `json:"provider"`
		Code     string `json:"code"`
		Verifier string `json:"verifier"`
		Redirect string `json:"redirect_uri"`
	}
	w.Header().Set("Cache-Control", "no-store")
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096))
	if decoder.Decode(&input) != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) ||
		input.Provider != "github" || input.Code == "" || input.Verifier == "" || input.Redirect == "" {
		sessionError(w, http.StatusBadRequest, "invalid_request")
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
	defer cancel()
	client := githubapp.New(a.githubTransport, a.signIn.ClientID, a.signIn.ClientSecret, input.Redirect)
	now := time.Now().UTC()
	tokens, err := client.Exchange(ctx, input.Code, input.Verifier, now)
	switch {
	case errors.Is(err, githubapp.ErrBadCode):
		sessionError(w, http.StatusBadRequest, "bad_code")
	case errors.Is(err, githubapp.ErrClientCredentials):
		sessionError(w, http.StatusBadGateway, "client_credentials")
	case err != nil:
		sessionError(w, http.StatusBadGateway, "github_unavailable")
	default:
		a.storeSession(ctx, w, client, tokens, now)
	}
}

func (a api) storeSession(ctx context.Context, w http.ResponseWriter, client *githubapp.Client, tokens githubapp.Tokens, now time.Time) {
	id, login, err := client.Identity(ctx, tokens.AccessToken, a.signIn.Org)
	if errors.Is(err, githubapp.ErrNotMember) {
		sessionError(w, http.StatusForbidden, "not_a_member")
		return
	}
	if err != nil {
		sessionError(w, http.StatusBadGateway, "github_unavailable")
		return
	}

	sessionID := newSessionID()
	keyID, access, refresh := a.signIn.Keys.SealTokens(sessionID, tokens.AccessToken, tokens.RefreshToken)
	expires := now.Add(7 * 24 * time.Hour)
	userID, err := a.sessions.SaveSession(ctx, database.NewSession{
		ID: sessionID, Provider: "github", ProviderUserID: strconv.FormatInt(id, 10), Login: login,
		KeyID: keyID, Access: access, Refresh: refresh, Expires: expires,
		AccessExpires: tokens.AccessExpires, RefreshExpires: tokens.RefreshExpires,
	})
	if err != nil {
		sessionError(w, http.StatusServiceUnavailable, "session_unavailable")
		return
	}

	writeJSON(w, http.StatusCreated, map[string]any{
		"session_id": sessionID, "expires_at": expires, "user": map[string]string{"id": userID, "login": login},
	})
}

func (a api) getSession(w http.ResponseWriter, r *http.Request) {
	user, err := a.sessions.GetSession(r.Context(), r.PathValue("id"))
	if err != nil {
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	writeJSON(w, http.StatusOK, user)
}

func (a api) revokeSession(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	id, keyID, access, err := a.sessions.RevokeSession(ctx, r.PathValue("id"))
	switch {
	case errors.Is(err, sql.ErrNoRows):
	case err != nil:
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	default:
		client := githubapp.New(a.githubTransport, a.signIn.ClientID, a.signIn.ClientSecret, "")
		token, err := a.signIn.Keys.OpenToken(id, keyID, access)
		if err != nil || client.Revoke(ctx, token) != nil {
			slog.WarnContext(ctx, "GitHub token revocation failed")
		}
	}
	w.WriteHeader(http.StatusNoContent)
}

func newSessionID() string {
	var id [16]byte
	rand.Read(id[:])
	id[6] = (id[6] & 0x0f) | 0x40 // Version 4.
	id[8] = (id[8] & 0x3f) | 0x80 // RFC 9562 variant.
	return fmt.Sprintf("%x-%x-%x-%x-%x", id[:4], id[4:6], id[6:8], id[8:10], id[10:])
}

func sessionError(w http.ResponseWriter, status int, code string) {
	writeJSON(w, status, map[string]string{"error": code})
}

func writeJSON(w http.ResponseWriter, status int, result any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(result)
}
