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
network_name="${container_name}"

config=$(POSTGRES_DATA_DIR=/tmp POSTGRES_LOG_DIR=/tmp docker compose \
  -f "${build_script%/*}/compose.yaml" config --no-env-resolution --format json)
exporter_image=$(jq -er '.services["postgres-exporter"].image' <<<"${config}")
pgdata=$(jq -er '.services.postgres.environment.PGDATA' <<<"${config}")

cleanup() {
  docker rm -fv "${exporter_name}" "${container_name}" >/dev/null 2>&1 || true
  docker network rm "${network_name}" >/dev/null 2>&1 || true
  docker image rm -f "${image_tag}" >/dev/null 2>&1 || true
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

docker exec -i "${container_name}" psql -U postgres -v ON_ERROR_STOP=1 <<'SQL'
CREATE EXTENSION IF NOT EXISTS age;
LOAD 'age';
SELECT extname, extversion FROM pg_extension WHERE extname = 'age';
CREATE EXTENSION IF NOT EXISTS pg_textsearch;
SELECT extname, extversion FROM pg_extension WHERE extname = 'pg_textsearch';
CREATE ROLE exporter_postgres LOGIN PASSWORD 'verify-exporter';
GRANT pg_monitor TO exporter_postgres;
SQL

docker exec "${container_name}" pgbackrest version

docker run -d --name "${exporter_name}" \
  --network "${network_name}" --network-alias pg-exporter \
  --cap-drop=ALL --security-opt=no-new-privileges:true \
  -e 'DATA_SOURCE_URI=postgres:5432/postgres?sslmode=disable' \
  -e DATA_SOURCE_USER=exporter_postgres \
  -e DATA_SOURCE_PASS=verify-exporter \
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
