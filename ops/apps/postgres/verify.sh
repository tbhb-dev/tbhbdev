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
suffix="${RANDOM:-0}-$$"
image_tag="shared-postgres-ci:${suffix}"
container_name="shared-postgres-ci-${suffix}"
exporter_name="${container_name}-exporter"
pgbouncer_name="${container_name}-pgbouncer"
network_name="${container_name}"

config=$(POSTGRES_DATA_DIR=/tmp POSTGRES_LOG_DIR=/tmp docker compose \
  -f "${build_script%/*}/compose.yaml" config --no-env-resolution --format json)
exporter_image=$(jq -er '.services["postgres-exporter"].image' <<<"${config}")
pgbouncer_image=$(jq -er '.services.pgbouncer.image' <<<"${config}")
pgdata=$(jq -er '.services.postgres.environment.PGDATA' <<<"${config}")
scratch=$(mktemp -d)

cleanup() {
  docker rm -fv "${pgbouncer_name}" "${exporter_name}" "${container_name}" >/dev/null 2>&1 || true
  docker network rm "${network_name}" >/dev/null 2>&1 || true
  docker image rm -f "${image_tag}" >/dev/null 2>&1 || true
  rm -rf "${scratch}"
}
trap cleanup EXIT

SOURCE_COMMIT=${SOURCE_COMMIT:-ci-verify} "${build_script}" "${image_tag}"
docker network create --internal "${network_name}" >/dev/null

docker run -d \
  --name "${container_name}" \
  --network "${network_name}" --network-alias postgres \
  --user 999:999 \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  -e PGDATA="${pgdata}" \
  -e POSTGRES_PASSWORD=verify-postgres \
  "${image_tag}" >/dev/null

ready=0
for _ in $(seq 1 30); do
  if docker exec "${container_name}" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then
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

major=$(docker exec "${container_name}" psql -U postgres -Atc "SELECT current_setting('server_version_num')::integer / 10000")
if [[ "${major}" != 19 ]]; then
  printf 'Expected Postgres 19, got %s\n' "${major}" >&2
  exit 1
fi

docker exec "${container_name}" pgbackrest version

# Verify provisioning twice on the image, then connect as an app through PgBouncer.
snapshot_state() {
  docker exec -i "${container_name}" psql -U postgres -At -v ON_ERROR_STOP=1 <<'SQL' || return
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

SELECT r.rolname, d.datname, s.setconfig
FROM pg_db_role_setting s
JOIN pg_roles r ON r.oid = s.setrole
LEFT JOIN pg_database d ON d.oid = s.setdatabase
ORDER BY r.rolname, d.datname;
SQL
  for database in postgres temporal temporal_visibility factory gateway graph; do
    docker exec "${container_name}" psql -U postgres -d "${database}" -At -v ON_ERROR_STOP=1 -c \
      "SELECT 'extension', current_database(), oid, extname, extversion FROM pg_extension ORDER BY extname;" || return
  done
}

export POSTGRES_CONTAINER="${container_name}" PGUSER=postgres
export PGBOUNCER_USERLIST_FILE="${scratch}/secrets/userlist.txt"
for role in temporal factory_owner factory_app factory_ro gateway_owner gateway_app \
  gateway_ro graph_owner graph_app graph_ro exporter_postgres pgbouncer_auth; do
  export "${role^^}_PASSWORD=verify-${role}"
done

"${build_script%/*}/provision.sh"
first_snapshot=$(snapshot_state)
"${build_script%/*}/provision.sh"
second_snapshot=$(snapshot_state)
diff -u <(printf '%s\n' "${first_snapshot}") <(printf '%s\n' "${second_snapshot}")

extensions=$(awk -F'|' '$1 == "extension" && $4 != "plpgsql" {print $2 "|" $4 "|" $5}' <<<"${first_snapshot}")
diff -u <(printf '%s\n' 'graph|age|1.8.0' 'graph|pg_textsearch|1.6.1') <(printf '%s\n' "${extensions}")

# Supply schema access as a test fixture. Graph schema grants belong to graph setup.
docker exec -i -e 'PGOPTIONS=-c search_path=ag_catalog' "${container_name}" \
  psql -U postgres -d graph -v ON_ERROR_STOP=1 <<'SQL'
SELECT create_graph('provisioning_probe');
GRANT USAGE ON SCHEMA ag_catalog TO graph_app;
SQL

# Compose escapes dollars when serializing the config. Docker env files use literal dollars.
jq -er '.services.pgbouncer.environment | to_entries[] | "\(.key)=\(.value | gsub("\\$\\$"; "$"))"' \
  <<<"${config}" >"${scratch}/pgbouncer.env"
# The secret is synthetic and its parent directory is private. Let UID 70 read the bind mount.
chmod 0644 "${PGBOUNCER_USERLIST_FILE}"
docker run -d --name "${pgbouncer_name}" \
  --network "${network_name}" --network-alias pgbouncer \
  --user 70:70 --cap-drop=ALL --security-opt=no-new-privileges:true \
  --env-file "${scratch}/pgbouncer.env" \
  --mount "type=bind,src=${PGBOUNCER_USERLIST_FILE},dst=/etc/pgbouncer/userlist.txt,readonly" \
  "${pgbouncer_image}" >/dev/null

for ((attempt = 1; attempt <= 30; attempt++)); do
  if docker exec "${container_name}" pg_isready -h pgbouncer -p 6432 >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
if ((attempt > 30)); then
  docker logs "${pgbouncer_name}" >&2
  echo "PgBouncer did not become ready in time." >&2
  exit 1
fi

answer=$(docker exec -i -e "PGPASSWORD=${GRAPH_APP_PASSWORD}" "${container_name}" \
  psql -h pgbouncer -p 6432 -U graph_app -d graph -At -v ON_ERROR_STOP=1 <<'SQL'
SELECT current_user, answer
FROM cypher('provisioning_probe', $$ RETURN 42 $$) AS (answer agtype);
SQL
)
diff -u <(printf '%s\n' 'graph_app|42') <(printf '%s\n' "${answer}")

docker run -d --name "${exporter_name}" \
  --network "${network_name}" --network-alias pg-exporter \
  --cap-drop=ALL --security-opt=no-new-privileges:true \
  -e 'DATA_SOURCE_URI=postgres:5432/postgres?sslmode=disable' \
  -e DATA_SOURCE_USER=exporter_postgres \
  -e "DATA_SOURCE_PASS=${EXPORTER_POSTGRES_PASSWORD}" \
  "${exporter_image}" >/dev/null

for ((attempt = 1; attempt <= 30; attempt++)); do
  if docker exec "${container_name}" timeout 5 bash -ec '
    exec 3<>/dev/tcp/pg-exporter/9187
    printf "GET /metrics HTTP/1.0\r\n\r\n" >&3
    cat <&3
  ' | grep -Fx 'pg_up 1'; then
    break
  fi
  sleep 1
done

if ((attempt > 30)); then
  docker logs "${exporter_name}" >&2 || true
  echo "Postgres exporter did not report pg_up 1." >&2
  exit 1
fi
