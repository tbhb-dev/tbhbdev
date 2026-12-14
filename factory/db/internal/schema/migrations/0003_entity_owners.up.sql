-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns

SET lock_timeout = '5s';

CREATE TABLE entity_owners (
    id uuid CONSTRAINT entity_owners_pkey PRIMARY KEY DEFAULT uuidv7(),
    entity_kind text NOT NULL CONSTRAINT entity_owners_entity_kind_check CHECK (entity_kind IN ('issue', 'pull_request')),
    repo text NOT NULL CONSTRAINT entity_owners_repo_check CHECK (repo <> ''),
    number bigint NOT NULL CONSTRAINT entity_owners_number_check CHECK (number > 0),
    user_id uuid NOT NULL CONSTRAINT entity_owners_user_id_fkey REFERENCES users (id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT entity_owners_entity_kind_repo_number_key UNIQUE (entity_kind, repo, number)
);

-- The table is new and empty, so a plain build blocks nothing.
-- squawk-ignore require-concurrent-index-creation
CREATE INDEX entity_owners_user_id_idx ON entity_owners (user_id);
