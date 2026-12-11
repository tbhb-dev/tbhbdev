#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Verify idempotent provisioning against a scratch Postgres 17 container.
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
container_name="postgres-provision-verify-${RANDOM:-0}-$$"

cleanup() {
  docker rm -f "${container_name}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker run -d --name "${container_name}" --user 999:999 --cap-drop=ALL \
  --security-opt=no-new-privileges:true -e POSTGRES_HOST_AUTH_METHOD=trust \
  postgres:17@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9 >/dev/null

ready=0
for _ in $(seq 1 30); do
  if docker exec "${container_name}" pg_isready -U postgres >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "${ready}" -ne 1 ]]; then
  docker logs "${container_name}" >&2 || true
  echo "Postgres did not become ready in time." >&2
  exit 1
fi

snapshot_state() {
  docker exec -i "${container_name}" psql -U postgres -At -v ON_ERROR_STOP=1 <<'SQL'
SELECT datname, pg_catalog.pg_get_userbyid(datdba), COALESCE(datacl::text, '')
FROM pg_database
WHERE datname IN ('temporal', 'temporal_visibility', 'factory', 'gateway', 'graph')
ORDER BY datname;

SELECT rolname, rolcanlogin, rolcreatedb, rolcreaterole, rolsuper, rolconnlimit, rolpassword
FROM pg_authid
WHERE rolname IN (
  'temporal', 'temporal_visibility', 'factory_owner', 'factory_app', 'factory_ro',
  'gateway_owner', 'gateway_app', 'gateway_ro', 'graph_owner', 'graph_app', 'graph_ro',
  'exporter_postgres', 'pgbouncer_auth'
)
ORDER BY rolname;

SELECT r.rolname, COALESCE(s.setconfig::text, '')
FROM pg_roles r
LEFT JOIN pg_db_role_setting s ON s.setrole = r.oid
WHERE r.rolname IN (
  'temporal', 'factory_owner', 'factory_app', 'factory_ro', 'gateway_owner', 'gateway_app',
  'gateway_ro', 'graph_owner', 'graph_app', 'graph_ro', 'exporter_postgres', 'pgbouncer_auth'
)
ORDER BY r.rolname;
SQL
}

for role in temporal factory_owner factory_app factory_ro gateway_owner gateway_app \
  gateway_ro graph_owner graph_app graph_ro exporter_postgres pgbouncer_auth; do
  export "${role^^}_PASSWORD=verify-${role}"
done

run_provisioning() {
  POSTGRES_CONTAINER="${container_name}" "${script_dir}/provision.sh"
}

client_sql() {
  local role=$1 db=$2
  shift 2
  docker exec -i "${container_name}" psql -U "${role}" -d "${db}" -At -v ON_ERROR_STOP=1 "$@"
}

run_provisioning
first_snapshot=$(snapshot_state)
# A table that exists before the next provisioning run, with its grants removed.
client_sql factory_owner factory -c 'CREATE TABLE public.legacy (id int)'
client_sql factory_owner factory -c 'REVOKE ALL ON public.legacy FROM factory_app, factory_ro'
run_provisioning
second_snapshot=$(snapshot_state)

if [[ "${first_snapshot}" != "${second_snapshot}" ]]; then
  diff -u <(printf '%s\n' "${first_snapshot}") <(printf '%s\n' "${second_snapshot}") >&2 || true
  echo "Second provisioning run changed server state." >&2
  exit 1
fi

for client in factory gateway graph; do
  client_sql "${client}_owner" "${client}" -c 'CREATE TABLE public.items (id int)'
  client_sql "${client}_app" "${client}" -c 'INSERT INTO public.items VALUES (1)'
  client_sql "${client}_ro" "${client}" -c 'SELECT id FROM public.items' >/dev/null
  if client_sql "${client}_ro" "${client}" -c 'INSERT INTO public.items VALUES (2)' 2>/dev/null; then
    echo "${client}_ro could insert." >&2
    exit 1
  fi
  if client_sql "${client}_app" "${client}" -c 'CREATE TABLE public.denied (id int)' 2>/dev/null; then
    echo "${client}_app could create a table." >&2
    exit 1
  fi
done

client_sql factory_app factory -c 'INSERT INTO public.legacy VALUES (1)'
client_sql factory_ro factory -c 'SELECT id FROM public.legacy' >/dev/null
