#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Restore the newest encrypted Postgres dump into a throwaway local container
# and verify each restored database with a row-count query.
set -euo pipefail
umask 077

usage() {
  printf 'Usage: %s [--allow-no-complete <prefix>]\n' "$0"
}

legacy_prefix=""
while [[ $# -gt 0 ]]; do
  case "$1" in
  --allow-no-complete)
    if [[ $# -lt 2 || -z "$2" || "$2" == -* ]]; then
      printf '%s: --allow-no-complete requires a dump prefix\n' "$0" >&2
      usage >&2
      exit 1
    fi
    legacy_prefix=${2%/}
    shift 2
    ;;
  --allow-no-complete=*)
    legacy_prefix=${1#*=}
    legacy_prefix=${legacy_prefix%/}
    if [[ -z "${legacy_prefix}" ]]; then
      printf '%s: --allow-no-complete requires a dump prefix\n' "$0" >&2
      usage >&2
      exit 1
    fi
    shift
    ;;
  -h | --help)
    usage
    exit 0
    ;;
  *)
    printf 'Unknown argument: %s\n' "$1" >&2
    usage >&2
    exit 1
    ;;
  esac
done

bucket=${POSTGRES_DUMP_BUCKET:?Set the bucket}
endpoint=${POSTGRES_DUMP_S3_ENDPOINT:?Set the S3 endpoint}
vault=${POSTGRES_BACKUP_VAULT:-backup}
key_ref="op://${vault}/postgres-dump-key/private_key"
image=shared-postgres:19
: "${AWS_ACCESS_KEY_ID:?Set the access key}" "${AWS_SECRET_ACCESS_KEY:?Set the secret key}"

work=$(mktemp -d "${TMPDIR:-/tmp}/restore-drill.XXXXXX")
container=""

cleanup() {
  rm -rf "${work}"
  if [[ -n "${container}" ]]; then
    docker rm -fv "${container}" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

key_file="${work}/dump.key"
if ! tbhbdev secret read "${key_ref}" >"${key_file}" 2>/dev/null || [[ ! -s "${key_file}" ]]; then
  printf 'Cannot read dump key from 1Password vault %s (%s)\n' "${vault}" "${key_ref}" >&2
  exit 1
fi
chmod 0600 "${key_file}"

prefixes=$(aws s3 ls --endpoint-url "${endpoint}" "s3://${bucket}/dumps/" |
  awk '$1 == "PRE" { sub(/\/$/, "", $2); print $2 }' |
  sort -r)
if [[ -z "${prefixes}" ]]; then
  printf 'No backups found in s3://%s/dumps/\n' "${bucket}" >&2
  exit 1
fi

mkdir -p "${work}/encrypted" "${work}/plain"
latest=""
if [[ -n "${legacy_prefix}" ]]; then
  if ! grep -Fxq "${legacy_prefix}" <<<"${prefixes}"; then
    printf 'Backup prefix %s not found in s3://%s/dumps/\n' "${legacy_prefix}" "${bucket}" >&2
    exit 1
  fi
  latest="${legacy_prefix}"
  rm -f "${work}/COMPLETE"
  if ! aws s3 cp --endpoint-url "${endpoint}" --only-show-errors \
    "s3://${bucket}/dumps/${latest}/COMPLETE" "${work}/COMPLETE" 2>/dev/null; then
    rm -f "${work}/COMPLETE"
  fi
else
  for candidate in ${prefixes}; do
    rm -f "${work}/COMPLETE"
    if aws s3 cp --endpoint-url "${endpoint}" --only-show-errors \
      "s3://${bucket}/dumps/${candidate}/COMPLETE" "${work}/COMPLETE" 2>/dev/null; then
      latest="${candidate}"
      break
    fi
  done
  if [[ -z "${latest}" ]]; then
    rm -f "${work}/COMPLETE"
    printf 'No complete backup found in s3://%s/dumps/ (pass --allow-no-complete <prefix> for pre-rollout dumps)\n' "${bucket}" >&2
    exit 1
  fi
fi

aws s3 cp --endpoint-url "${endpoint}" --recursive --only-show-errors \
  "s3://${bucket}/dumps/${latest}/" "${work}/encrypted/"

if [[ -f "${work}/COMPLETE" ]]; then
  while IFS= read -r expected; do
    [[ -z "${expected}" ]] && continue
    if [[ ! -f "${work}/encrypted/${expected}" ]]; then
      printf 'Backup %s is incomplete (missing %s)\n' "${latest}" "${expected}" >&2
      exit 1
    fi
  done <"${work}/COMPLETE"
fi

shopt -s nullglob
for enc in "${work}/encrypted/"*.age; do
  base=$(basename "${enc}" .age)
  age --decrypt --identity "${key_file}" --output "${work}/plain/${base}" "${enc}"
done

if [[ ! -f "${work}/plain/roles.sql" ]]; then
  printf 'No roles dump found in backup %s\n' "${latest}" >&2
  exit 1
fi

dump_count=0
for _ in "${work}/plain/"*.dump; do
  dump_count=$((dump_count + 1))
done
if ((dump_count == 0)); then
  printf 'No database dump found in backup %s\n' "${latest}" >&2
  exit 1
fi

container="postgres-restore-drill-$$"
docker run -d \
  --runtime runc \
  --name "${container}" \
  --user 999:999 \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  -e POSTGRES_PASSWORD=restore-drill \
  "${image}" postgres -c shared_preload_libraries=age,pg_textsearch >/dev/null

ready=0
for _ in $(seq 1 30); do
  if docker exec "${container}" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if ((ready != 1)); then
  printf 'Scratch container %s did not become ready\n' "${container}" >&2
  exit 1
fi

{ grep -Ev '^CREATE ROLE postgres;$' "${work}/plain/roles.sql" || true; } |
  docker exec -i "${container}" psql -U postgres -v ON_ERROR_STOP=1 >/dev/null

row_sql="SELECT COALESCE(sum((xpath('/row/cnt/text()', query_to_xml(format('SELECT count(*) AS cnt FROM %I.%I', schemaname, tablename), false, true, '')))[1]::text::bigint), 0) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema');"

for dump in "${work}/plain/"*.dump; do
  db=$(basename "${dump}" .dump)
  if [[ ! "${db}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
    printf 'Invalid database name in dump: %s\n' "${db}" >&2
    exit 1
  fi
  docker exec -i "${container}" pg_restore -U postgres --create --dbname=postgres \
    --exit-on-error <"${dump}"
  count=$(docker exec "${container}" psql -U postgres -d "${db}" \
    -At -v ON_ERROR_STOP=1 -c "${row_sql}")
  if [[ ! "${count}" =~ ^[0-9]+$ ]]; then
    printf 'Unexpected row count for %s: %s\n' "${db}" "${count}" >&2
    exit 1
  fi
  printf 'backup=%s database=%s rows=%s\n' "${latest}" "${db}" "${count}"
done
