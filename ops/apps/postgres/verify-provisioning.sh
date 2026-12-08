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

docker run -d \
  --name "${container_name}" \
  --user 999:999 \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  -e POSTGRES_HOST_AUTH_METHOD=trust \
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
  'temporal', 'temporal_visibility',
  'factory_owner', 'factory_app', 'factory_ro',
  'gateway_owner', 'gateway_app', 'gateway_ro',
  'graph_owner', 'graph_app', 'graph_ro',
  'exporter_postgres', 'pgbouncer_auth'
)
ORDER BY rolname;

SELECT r.rolname, COALESCE(s.setconfig::text, '')
FROM pg_roles r
LEFT JOIN pg_db_role_setting s ON s.setrole = r.oid
WHERE r.rolname IN (
  'temporal', 'factory_owner', 'factory_app', 'factory_ro',
  'gateway_owner', 'gateway_app', 'gateway_ro',
  'graph_owner', 'graph_app', 'graph_ro',
  'exporter_postgres', 'pgbouncer_auth'
)
ORDER BY r.rolname;
SQL
}

run_provisioning() {
  POSTGRES_CONTAINER="${container_name}" \
    TEMPORAL_PASSWORD="verify-temporal" \
    FACTORY_OWNER_PASSWORD="verify-factory-owner" \
    FACTORY_APP_PASSWORD="verify-factory-app" \
    FACTORY_RO_PASSWORD="verify-factory-ro" \
    GATEWAY_OWNER_PASSWORD="verify-gateway-owner" \
    GATEWAY_APP_PASSWORD="verify-gateway-app" \
    GATEWAY_RO_PASSWORD="verify-gateway-ro" \
    GRAPH_OWNER_PASSWORD="verify-graph-owner" \
    GRAPH_APP_PASSWORD="verify-graph-app" \
    GRAPH_RO_PASSWORD="verify-graph-ro" \
    EXPORTER_POSTGRES_PASSWORD="verify-exporter" \
    PGBOUNCER_AUTH_PASSWORD="verify-pgbouncer" \
    "${script_dir}/provision.sh"
}

run_provisioning
first_snapshot=$(snapshot_state)
run_provisioning
second_snapshot=$(snapshot_state)

if [[ "${first_snapshot}" != "${second_snapshot}" ]]; then
  diff -u <(printf '%s\n' "${first_snapshot}") <(printf '%s\n' "${second_snapshot}") >&2 || true
  echo "Second provisioning run changed server state." >&2
  exit 1
fi
