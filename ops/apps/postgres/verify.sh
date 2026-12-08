#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail

if [[ -n ${BUILD_RLOCATIONPATH:-} ]]; then
  build_script=${TEST_SRCDIR:?}/${BUILD_RLOCATIONPATH}
else
  script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
  if [[ -x "${script_dir}/build.sh" ]]; then
    build_script="${script_dir}/build.sh"
  elif [[ -x "${script_dir}/apps/postgres/build.sh" ]]; then
    build_script="${script_dir}/apps/postgres/build.sh"
  else
    echo "build.sh not found relative to ${script_dir}" >&2
    exit 1
  fi
fi
if [[ -n ${PROVISION_RLOCATIONPATH:-} ]]; then
  provision_script=${TEST_SRCDIR:?}/${PROVISION_RLOCATIONPATH}
else
  script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
  if [[ -x "${script_dir}/provision.sh" ]]; then
    provision_script="${script_dir}/provision.sh"
  else
    provision_script="${script_dir}/apps/postgres/provision.sh"
  fi
fi
suffix="${RANDOM:-0}-$$"
image_tag="shared-postgres-ci:${suffix}"
container_name="shared-postgres-ci-${suffix}"

cleanup() {
  docker rm -f "${container_name}" >/dev/null 2>&1 || true
  docker image rm -f "${image_tag}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

SOURCE_COMMIT=${SOURCE_COMMIT:-ci-verify} "${build_script}" "${image_tag}"

docker run -d \
  --name "${container_name}" \
  --user 999:999 \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  -e POSTGRES_HOST_AUTH_METHOD=trust \
  "${image_tag}" >/dev/null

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

docker exec -i "${container_name}" psql -U postgres -v ON_ERROR_STOP=1 <<'SQL'
CREATE EXTENSION IF NOT EXISTS age;
LOAD 'age';
SELECT extname, extversion FROM pg_extension WHERE extname = 'age';
CREATE EXTENSION IF NOT EXISTS pg_textsearch;
SELECT extname, extversion FROM pg_extension WHERE extname = 'pg_textsearch';
SQL

docker exec "${container_name}" pgbackrest version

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
    "${provision_script}"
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
