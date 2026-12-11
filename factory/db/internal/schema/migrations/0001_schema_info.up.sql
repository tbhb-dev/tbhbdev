-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns

CREATE TABLE schema_info (
    id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO schema_info (id) VALUES (1);
