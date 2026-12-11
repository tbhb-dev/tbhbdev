-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns

-- Breaks database-015 (varchar) and database-032 (plain CREATE INDEX on an existing table).
ALTER TABLE users ADD COLUMN nickname varchar(10);

CREATE INDEX users_nickname_idx ON users (nickname);
