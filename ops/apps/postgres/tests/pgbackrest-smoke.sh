#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail
umask 077

image=$1
pgdata=$2
preload=$3
archive_command=$4
fixture=$5

app_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
real_docker=$(command -v docker)
mkdir -p "${fixture}/bin" "${fixture}/conf.d"
chmod 0755 "${fixture}" "${fixture}/conf.d"

grep -Ev '^repo1-(type|path|s3-)' "${app_dir}/pgbackrest.conf" >"${fixture}/pgbackrest.conf"
cat >"${fixture}/conf.d/repo.conf" <<'INI'
[global]
repo1-type=posix
repo1-path=/var/lib/pgbackrest/repo
repo1-cipher-pass=verify-pgbackrest-cipher-pass
INI
chmod 0644 "${fixture}/pgbackrest.conf" "${fixture}/conf.d/repo.conf"

container=
cleanup() {
  if [[ -n "${container}" ]]; then
    "${real_docker}" rm -fv "${container}" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

container=$("${real_docker}" run -d \
  --runtime runc \
  --network none \
  --user 999:999 \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  -e PGDATA="${pgdata}" \
  -e POSTGRES_PASSWORD=verify-pgbackrest \
  -v "${fixture}/pgbackrest.conf:/etc/pgbackrest/pgbackrest.conf:ro" \
  -v "${fixture}/conf.d:/etc/pgbackrest/conf.d:ro" \
  "${image}" postgres -c "${preload}" -c archive_mode=on -c "${archive_command}")

ready=0
for _ in $(seq 1 30); do
  # pgBackRest needs a primary, so wait until the server is out of recovery.
  recovery=$("${real_docker}" exec "${container}" psql -h 127.0.0.1 -U postgres -Atc 'SELECT pg_is_in_recovery()' 2>/dev/null) || true
  if [[ "${recovery}" == f ]]; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "${ready}" -ne 1 ]]; then
  "${real_docker}" logs "${container}" >&2 || true
  printf 'pgBackRest smoke Postgres did not become ready in time.\n' >&2
  exit 1
fi

export PGBACKREST_SMOKE_CONTAINER=${container}
export PGBACKREST_SMOKE_DOCKER=${real_docker}
cat >"${fixture}/bin/docker" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
args=("$@")
for index in "${!args[@]}"; do
  if [[ ${args[index]} == postgres-postgres-1 ]]; then
    args[index]=${PGBACKREST_SMOKE_CONTAINER}
  fi
done
exec "${PGBACKREST_SMOKE_DOCKER}" "${args[@]}"
SH
chmod 0755 "${fixture}/bin/docker"

PATH="${fixture}/bin:${PATH}" \
  POSTGRES_PGBACKREST_STATUS="${fixture}/status.json" \
  "${app_dir}/backup/postgres-pgbackrest.sh"

jq -e '.exit_code == 0' "${fixture}/status.json" >/dev/null
"${real_docker}" exec "${container}" pgbackrest --stanza=main info --output=json |
  jq -e '.[0].name == "main" and .[0].status.code == 0 and any(.[0].backup[]; .type == "full")' >/dev/null
