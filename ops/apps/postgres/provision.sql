-- SPDX-License-Identifier: Apache-2.0
-- Copyright Tony Burns
--
-- Idempotent provisioning for the shared Postgres 17 server.
-- Expects psql password variables (:'<role>_password') from vault references.

SET password_encryption = 'scram-sha-256';

-- Temporal roles (moved from the Temporal deployment setup).
SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 50 PASSWORD %L',
  'temporal', :'temporal_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'temporal')\gexec
ALTER ROLE temporal WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 50;
ALTER ROLE temporal SET statement_timeout = '60s';
ALTER ROLE temporal SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE temporal SET lock_timeout = '10s';

SELECT format(
  'CREATE ROLE %I WITH NOLOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION',
  'temporal_visibility'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'temporal_visibility')\gexec
ALTER ROLE temporal_visibility WITH NOLOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION;
GRANT temporal_visibility TO temporal;

-- Client roles: factory, gateway, graph (owner, app, read-only).
SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 5 PASSWORD %L',
  'factory_owner', :'factory_owner_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'factory_owner')\gexec
ALTER ROLE factory_owner WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 5;
ALTER ROLE factory_owner SET statement_timeout = '300s';
ALTER ROLE factory_owner SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE factory_owner SET lock_timeout = '10s';

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 25 PASSWORD %L',
  'factory_app', :'factory_app_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'factory_app')\gexec
ALTER ROLE factory_app WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 25;
ALTER ROLE factory_app SET statement_timeout = '30s';
ALTER ROLE factory_app SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE factory_app SET lock_timeout = '5s';

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 10 PASSWORD %L',
  'factory_ro', :'factory_ro_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'factory_ro')\gexec
ALTER ROLE factory_ro WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 10;
ALTER ROLE factory_ro SET statement_timeout = '30s';
ALTER ROLE factory_ro SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE factory_ro SET default_transaction_read_only = on;

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 5 PASSWORD %L',
  'gateway_owner', :'gateway_owner_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gateway_owner')\gexec
ALTER ROLE gateway_owner WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 5;
ALTER ROLE gateway_owner SET statement_timeout = '300s';
ALTER ROLE gateway_owner SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE gateway_owner SET lock_timeout = '10s';

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 25 PASSWORD %L',
  'gateway_app', :'gateway_app_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gateway_app')\gexec
ALTER ROLE gateway_app WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 25;
ALTER ROLE gateway_app SET statement_timeout = '30s';
ALTER ROLE gateway_app SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE gateway_app SET lock_timeout = '5s';

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 10 PASSWORD %L',
  'gateway_ro', :'gateway_ro_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gateway_ro')\gexec
ALTER ROLE gateway_ro WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 10;
ALTER ROLE gateway_ro SET statement_timeout = '30s';
ALTER ROLE gateway_ro SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE gateway_ro SET default_transaction_read_only = on;

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 5 PASSWORD %L',
  'graph_owner', :'graph_owner_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'graph_owner')\gexec
ALTER ROLE graph_owner WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 5;
ALTER ROLE graph_owner SET statement_timeout = '300s';
ALTER ROLE graph_owner SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE graph_owner SET lock_timeout = '10s';

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 25 PASSWORD %L',
  'graph_app', :'graph_app_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'graph_app')\gexec
ALTER ROLE graph_app WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 25;
ALTER ROLE graph_app SET statement_timeout = '30s';
ALTER ROLE graph_app SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE graph_app SET lock_timeout = '5s';

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 10 PASSWORD %L',
  'graph_ro', :'graph_ro_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'graph_ro')\gexec
ALTER ROLE graph_ro WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 10;
ALTER ROLE graph_ro SET statement_timeout = '30s';
ALTER ROLE graph_ro SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE graph_ro SET default_transaction_read_only = on;

-- Infrastructure roles: metrics exporter and PgBouncer auth_query.
SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 5 PASSWORD %L',
  'exporter_postgres', :'exporter_postgres_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'exporter_postgres')\gexec
ALTER ROLE exporter_postgres WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 5;
ALTER ROLE exporter_postgres SET statement_timeout = '10s';
ALTER ROLE exporter_postgres SET idle_in_transaction_session_timeout = '10s';
GRANT pg_monitor TO exporter_postgres;

SELECT format(
  'CREATE ROLE %I WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 10 PASSWORD %L',
  'pgbouncer_auth', :'pgbouncer_auth_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgbouncer_auth')\gexec
ALTER ROLE pgbouncer_auth WITH LOGIN NOCREATEDB NOCREATEROLE NOSUPERUSER NOREPLICATION CONNECTION LIMIT 10;
ALTER ROLE pgbouncer_auth SET statement_timeout = '5s';
ALTER ROLE pgbouncer_auth SET idle_in_transaction_session_timeout = '5s';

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
