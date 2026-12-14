-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns

SET lock_timeout = '5s';

-- The API saves the status, safe body, and headers with the claim, so a retry replays them.
ALTER TABLE write_receipts
    ADD COLUMN response_status smallint,
    ADD COLUMN response_body bytea,
    ADD COLUMN response_headers jsonb;
