#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Restore the newest encrypted Postgres dump into a throwaway container on the
# ops host and verify it answers a row count query. Expects the age private key
# from the backup vault (via `op run --env-file=restore-drill.env`), or stops
# before restoring and names the vault.
set -euo pipefail

vault=${POSTGRES_BACKUP_VAULT:-backup}
key=${POSTGRES_DUMP_AGE_KEY:-}
if [[ -z "${key}" || "${key}" == op://* ]]; then
  printf "Missing or unresolved dump key from vault '%s'; run under op run with restore-drill.env.\n" \
    "${vault}" >&2
  exit 1
fi

bucket=${POSTGRES_DUMP_BUCKET:?Set the bucket}
endpoint=${POSTGRES_DUMP_S3_ENDPOINT:?Set the S3 endpoint}
: "${AWS_ACCESS_KEY_ID:?Set the access key}" "${AWS_SECRET_ACCESS_KEY:?Set the secret key}"

work=$(mktemp -d)
container="postgres-restore-drill-$$-${RANDOM:-0}"
cleanup() {
  docker rm -fv "${container}" >/dev/null 2>&1 || true
  rm -rf "${work}"
}
trap cleanup EXIT

umask 077
printf '%s\n' "${key}" >"${work}/age.key"

prefixes=$(aws s3 ls --endpoint-url "${endpoint}" "s3://${bucket}/dumps/" |
  awk '/PRE / {print $2}' | tr -d '/' | sort -r)
newest=""
for prefix in ${prefixes}; do
  complete=$(aws s3 ls --endpoint-url "${endpoint}" "s3://${bucket}/dumps/${prefix}/COMPLETE" 2>/dev/null || true)
  if [[ -n "${complete}" ]]; then
    newest="${prefix}"
    break
  fi
done
if [[ -z "${newest}" ]]; then
  printf 'No complete dumps found under s3://%s/dumps/\n' "${bucket}" >&2
  exit 1
fi

mkdir -p "${work}/dumps"
aws s3 cp --endpoint-url "${endpoint}" --recursive --only-show-errors \
  "s3://${bucket}/dumps/${newest}/" "${work}/dumps/"

for encrypted in "${work}/dumps/"*.age; do
  [[ -e "${encrypted}" ]] || continue
  age --decrypt --identity "${work}/age.key" --output "${encrypted%.age}" "${encrypted}"
done

image=${POSTGRES_RESTORE_IMAGE:-shared-postgres:19}
docker run -d \
  --runtime runc \
  --name "${container}" \
  --user 999:999 \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  -e POSTGRES_PASSWORD=restore-drill \
  "${image}" >/dev/null

ready=0
for _ in $(seq 1 30); do
  if docker exec "${container}" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "${ready}" -ne 1 ]]; then
  printf 'Throwaway Postgres container did not become ready in time.\n' >&2
  exit 1
fi

if [[ -f "${work}/dumps/roles.sql" ]]; then
  sed -E '/^CREATE ROLE ("postgres"|postgres);$/d' "${work}/dumps/roles.sql" |
    docker exec -i "${container}" psql -U postgres -v ON_ERROR_STOP=1
fi

target_db=${POSTGRES_RESTORE_DB:-}
for dump in "${work}/dumps/"*.dump; do
  [[ -e "${dump}" ]] || continue
  db=$(basename "${dump}" .dump)
  [[ -n "${target_db}" ]] || target_db="${db}"
  docker exec "${container}" createdb -U postgres "${db}"
  docker exec -i "${container}" pg_restore -U postgres --dbname="${db}" --no-owner --exit-on-error <"${dump}"
done

if [[ -z "${target_db}" ]]; then
  printf 'No database dump found in s3://%s/dumps/%s/\n' "${bucket}" "${newest}" >&2
  exit 1
fi

query=${POSTGRES_RESTORE_QUERY:-SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'}
count=$(docker exec "${container}" psql -U postgres -d "${target_db}" -Atc "${query}")
printf 'restored_db=%s row_count=%s\n' "${target_db}" "${count}"
