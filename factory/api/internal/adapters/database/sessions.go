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
