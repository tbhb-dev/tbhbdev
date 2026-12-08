-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns
--
-- Idempotent provisioning for the shared Postgres 17 server.
-- Expects psql password variables (:'<role>_password') from vault references.

SET password_encryption = 'scram-sha-256';

-- Login roles: temporal, client roles (factory, gateway, graph), and infra roles.
SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT %s PASSWORD %L',
  r.name, r.conn, r.pw
)
FROM (VALUES
  ('temporal', :'temporal_password', 50),
  ('factory_owner', :'factory_owner_password', 5),
  ('factory_app', :'factory_app_password', 25),
  ('factory_ro', :'factory_ro_password', 10),
  ('gateway_owner', :'gateway_owner_password', 5),
  ('gateway_app', :'gateway_app_password', 25),
  ('gateway_ro', :'gateway_ro_password', 10),
  ('graph_owner', :'graph_owner_password', 5),
  ('graph_app', :'graph_app_password', 25),
  ('graph_ro', :'graph_ro_password', 10),
  ('exporter_postgres', :'exporter_postgres_password', 5),
  ('pgbouncer_auth', :'pgbouncer_auth_password', 10)
) AS r(name, pw, conn)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r.name)\gexec

SELECT format(
  'ALTER ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT %s;'
  || ' ALTER ROLE %I SET statement_timeout = %L;'
  || ' ALTER ROLE %I SET idle_in_transaction_session_timeout = %L;'
  || CASE WHEN r.lock IS NOT NULL THEN format(' ALTER ROLE %I SET lock_timeout = %L;', r.name, r.lock) ELSE '' END
  || CASE WHEN r.ro THEN format(' ALTER ROLE %I SET default_transaction_read_only = on;', r.name) ELSE '' END,
  r.name, r.conn, r.name, r.stmt, r.name, r.idle
)
FROM (VALUES
  ('temporal', 50, '60s', '60s', '10s', false),
  ('factory_owner', 5, '300s', '60s', '10s', false),
  ('factory_app', 25, '30s', '30s', '5s', false),
  ('factory_ro', 10, '30s', '30s', NULL, true),
  ('gateway_owner', 5, '300s', '60s', '10s', false),
  ('gateway_app', 25, '30s', '30s', '5s', false),
  ('gateway_ro', 10, '30s', '30s', NULL, true),
  ('graph_owner', 5, '300s', '60s', '10s', false),
  ('graph_app', 25, '30s', '30s', '5s', false),
  ('graph_ro', 10, '30s', '30s', NULL, true),
  ('exporter_postgres', 5, '10s', '10s', NULL, false),
  ('pgbouncer_auth', 10, '5s', '5s', NULL, false)
) AS r(name, conn, stmt, idle, lock, ro)\gexec

SELECT format(
  'CREATE ROLE %I WITH NOLOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION',
  'temporal_visibility'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'temporal_visibility')\gexec
ALTER ROLE temporal_visibility WITH NOLOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION;
GRANT temporal_visibility TO temporal;
GRANT pg_monitor TO exporter_postgres;

-- Databases, owners, and connect grants.
SELECT format('CREATE DATABASE %I OWNER %I', 'temporal', 'temporal')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'temporal')\gexec
SELECT format('CREATE DATABASE %I OWNER %I', 'temporal_visibility', 'temporal_visibility')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'temporal_visibility')\gexec
SELECT format('CREATE DATABASE %I OWNER %I', 'factory', 'factory_owner')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'factory')\gexec
SELECT format('CREATE DATABASE %I OWNER %I', 'gateway', 'gateway_owner')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'gateway')\gexec
SELECT format('CREATE DATABASE %I OWNER %I', 'graph', 'graph_owner')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'graph')\gexec

REVOKE CONNECT, CREATE, TEMPORARY ON DATABASE temporal FROM PUBLIC;
GRANT CONNECT ON DATABASE temporal TO temporal;
REVOKE CONNECT, CREATE, TEMPORARY ON DATABASE temporal_visibility FROM PUBLIC;
GRANT CONNECT ON DATABASE temporal_visibility TO temporal, temporal_visibility;
REVOKE CONNECT, CREATE, TEMPORARY ON DATABASE factory FROM PUBLIC;
GRANT CONNECT ON DATABASE factory TO factory_owner, factory_app, factory_ro;
REVOKE CONNECT, CREATE, TEMPORARY ON DATABASE gateway FROM PUBLIC;
GRANT CONNECT ON DATABASE gateway TO gateway_owner, gateway_app, gateway_ro;
REVOKE CONNECT, CREATE, TEMPORARY ON DATABASE graph FROM PUBLIC;
GRANT CONNECT ON DATABASE graph TO graph_owner, graph_app, graph_ro;

\connect temporal
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
\connect temporal_visibility
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
\connect factory
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
\connect gateway
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
\connect graph
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- PgBouncer authentication query in the postgres database.
\connect postgres
CREATE SCHEMA IF NOT EXISTS pgbouncer_auth AUTHORIZATION postgres;
REVOKE ALL ON SCHEMA pgbouncer_auth FROM PUBLIC;
GRANT USAGE ON SCHEMA pgbouncer_auth TO pgbouncer_auth;

CREATE OR REPLACE FUNCTION pgbouncer_auth.get_auth(p_usename text)
RETURNS TABLE(usename name, passwd text)
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT rolname, rolpassword
  FROM pg_catalog.pg_authid
  WHERE rolname = p_usename AND rolcanlogin;
$$;

REVOKE ALL ON FUNCTION pgbouncer_auth.get_auth(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION pgbouncer_auth.get_auth(text) TO pgbouncer_auth;
