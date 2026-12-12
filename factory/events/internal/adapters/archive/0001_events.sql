-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns

CREATE TABLE public.events (
    provider text NOT NULL,
    delivery_id text NOT NULL,
    event_name text NOT NULL,
    received_at timestamptz NOT NULL,
    payload bytea NOT NULL,
    PRIMARY KEY (provider, delivery_id)
);
