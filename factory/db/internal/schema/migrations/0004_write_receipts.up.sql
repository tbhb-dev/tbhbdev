-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns

SET lock_timeout = '5s';

CREATE TABLE write_receipts (
    id uuid CONSTRAINT write_receipts_pkey PRIMARY KEY DEFAULT uuidv7(),
    env text NOT NULL,
    principal text NOT NULL,
    subject text,
    operation text NOT NULL,
    target text NOT NULL,
    key uuid NOT NULL,
    request_hash bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT (now() + interval '24 hours'),
    CONSTRAINT write_receipts_env_principal_subject_operation_target_key_key
        UNIQUE NULLS NOT DISTINCT (env, principal, subject, operation, target, key),
    CONSTRAINT write_receipts_key_check CHECK (uuid_extract_version(key) IS NOT DISTINCT FROM 4),
    CONSTRAINT write_receipts_request_hash_check CHECK (octet_length(request_hash) = 32),
    CONSTRAINT write_receipts_expires_at_created_at_check CHECK (expires_at >= created_at + interval '24 hours')
);
