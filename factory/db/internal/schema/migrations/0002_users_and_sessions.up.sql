-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns

SET lock_timeout = '5s';

CREATE TABLE users (
    id uuid CONSTRAINT users_pkey PRIMARY KEY DEFAULT uuidv7(),
    provider text NOT NULL,
    provider_user_id text NOT NULL,
    login text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    last_sign_in_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT users_provider_provider_user_id_key UNIQUE (provider, provider_user_id)
);

-- The API generates the session id, because it is the associated data for the sealed tokens.
CREATE TABLE user_sessions (
    id uuid CONSTRAINT user_sessions_pkey PRIMARY KEY,
    user_id uuid NOT NULL CONSTRAINT user_sessions_user_id_fkey REFERENCES users (id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    access_token_sealed bytea NOT NULL,
    access_expires_at timestamptz NOT NULL,
    refresh_token_sealed bytea NOT NULL,
    refresh_expires_at timestamptz NOT NULL,
    key_id text NOT NULL
);

-- The table is new and empty, so a plain build blocks nothing.
-- squawk-ignore require-concurrent-index-creation
CREATE INDEX user_sessions_user_id_idx ON user_sessions (user_id);
