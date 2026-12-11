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

# Run SQL on a client database as the given role over the local trust socket.
psql_as() {
  local role=$1 db=$2
  shift 2
  docker exec -i "${container_name}" psql -U "${role}" -d "${db}" -At -v ON_ERROR_STOP=1 "$@"
}

# Run SQL that must be refused; fail when it succeeds.
expect_denied() {
  if psql_as "$@" >/dev/null 2>&1; then
    echo "Expected denial for: $*" >&2
    exit 1
  fi
}

check_client_grants() {
  local client=$1 table=$2 owner="${1}_owner" app="${1}_app" ro="${1}_ro"
  psql_as "${app}" "${client}" -c "INSERT INTO ${table} (id) VALUES (1)" >/dev/null
  psql_as "${app}" "${client}" -c "UPDATE ${table} SET id = 2" >/dev/null
  local seen can_insert
  seen=$(psql_as "${ro}" "${client}" -c "SELECT id FROM ${table}")
  [[ "${seen}" == 2 ]]
  # The read-only role has no write privilege, not merely a read-only session.
  can_insert=$(psql_as postgres "${client}" -c \
    "SELECT has_table_privilege('${ro}', 'public.${table}', 'INSERT')")
  [[ "${can_insert}" == f ]]
  expect_denied "${ro}" "${client}" -c "INSERT INTO ${table} (id) VALUES (3)"
  expect_denied "${app}" "${client}" -c "CREATE TABLE ${table}_denied (id int)"
  psql_as "${owner}" "${client}" -c "DROP TABLE ${table}"
}

run_provisioning
first_snapshot=$(snapshot_state)
for client in factory gateway graph; do
  # A table created after provisioning gets the default privileges.
  psql_as "${client}_owner" "${client}" -c "CREATE TABLE new_table (id int)" >/dev/null
  check_client_grants "${client}" new_table
  # A table created before provisioning ran gets the grants from the next run.
  psql_as "${client}_owner" "${client}" -c "CREATE TABLE old_table (id int)" >/dev/null
  psql_as "${client}_owner" "${client}" \
    -c "REVOKE ALL ON old_table FROM ${client}_app, ${client}_ro" >/dev/null
done
run_provisioning
for client in factory gateway graph; do
  check_client_grants "${client}" old_table
done
second_snapshot=$(snapshot_state)

if [[ "${first_snapshot}" != "${second_snapshot}" ]]; then
  diff -u <(printf '%s\n' "${first_snapshot}") <(printf '%s\n' "${second_snapshot}") >&2 || true
  echo "Second provisioning run changed server state." >&2
  exit 1
fi
