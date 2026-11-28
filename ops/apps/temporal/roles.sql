-- First-run Postgres roles for Temporal.
-- Run inside the postgres container as user 999 with:
--   psql -U postgres -d postgres -v temporal_password=... -v exporter_password=... -f /etc/postgresql/roles.sql
\set ON_ERROR_STOP on

SET password_encryption = 'scram-sha-256';

CREATE ROLE temporal LOGIN CREATEDB PASSWORD :'temporal_password';
CREATE ROLE temporal_exporter LOGIN PASSWORD :'exporter_password';
GRANT pg_monitor TO temporal_exporter;
