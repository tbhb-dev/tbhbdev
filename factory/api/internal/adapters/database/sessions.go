// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package database

import (
	"context"
	"time"
)

// NewSession carries the identity and sealed tokens for a successful sign-in.
type NewSession struct {
	ID, Provider, ProviderUserID, Login, KeyID string
	Access, Refresh                            []byte
	Expires, AccessExpires, RefreshExpires     time.Time
}

// SaveSession upserts the user and inserts the session in one SQL statement.
func (d *DB) SaveSession(ctx context.Context, s NewSession) (string, error) {
	var userID string
	err := d.pool.QueryRowContext(ctx, `
		WITH signed_in AS (
			INSERT INTO users (provider, provider_user_id, login)
			VALUES ($1, $2, $3)
			ON CONFLICT (provider, provider_user_id) DO UPDATE
			SET login = EXCLUDED.login, updated_at = now(), last_sign_in_at = now()
			RETURNING id
		)
		INSERT INTO user_sessions (
			id, user_id, expires_at, access_token_sealed, access_expires_at,
			refresh_token_sealed, refresh_expires_at, key_id
		)
		SELECT $4, id, $5, $6, $7, $8, $9, $10 FROM signed_in
		RETURNING user_id`,
		s.Provider, s.ProviderUserID, s.Login, s.ID, s.Expires,
		s.Access, s.AccessExpires, s.Refresh, s.RefreshExpires, s.KeyID,
	).Scan(&userID)

	return userID, err
}

// SessionUser is the identity returned for a live session.
type SessionUser struct {
	ID    string `json:"id"`
	Login string `json:"login"`
}

// GetSession returns the user for a live session and updates its idle deadline.
func (d *DB) GetSession(ctx context.Context, id string) (SessionUser, error) {
	var user SessionUser
	err := d.pool.QueryRowContext(ctx, `
		UPDATE user_sessions s SET last_seen_at = now(), updated_at = now() FROM users u
		WHERE s.id = (CASE WHEN pg_input_is_valid($1::text, 'uuid') THEN $1::text END)::uuid
			AND s.user_id = u.id AND s.revoked_at IS NULL
			AND s.expires_at > now() AND s.last_seen_at > now() - interval '24 hours'
		RETURNING u.id, u.login`, id).Scan(&user.ID, &user.Login)
	return user, err
}

// RevokeSession ends a session and returns its sealed access token.
func (d *DB) RevokeSession(ctx context.Context, id string) (string, string, []byte, error) {
	var sessionID, keyID string
	var access []byte
	err := d.pool.QueryRowContext(ctx, `
		UPDATE user_sessions SET revoked_at = now(), updated_at = now()
		WHERE id = (CASE WHEN pg_input_is_valid($1::text, 'uuid') THEN $1::text END)::uuid AND revoked_at IS NULL
		RETURNING id, key_id, access_token_sealed`, id).Scan(&sessionID, &keyID, &access)
	return sessionID, keyID, access, err
}
