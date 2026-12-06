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
