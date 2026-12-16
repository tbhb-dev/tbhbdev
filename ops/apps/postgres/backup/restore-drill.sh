#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail
umask 077

work=$(mktemp -d)
container=
cleanup() {
  rm -rf "${work}"
  if [[ -n "${container}" ]]; then
    docker rm -fv "${container}" >/dev/null
  fi
}
trap cleanup EXIT

key="${work}/dump.key"
if ! op read op://backup/postgres-dump-key/private_key >"${key}" 2>/dev/null || [[ ! -s "${key}" ]]; then
  printf 'Cannot read the PostgreSQL dump key from 1Password vault backup.\n' >&2
  exit 1
fi

bucket=${POSTGRES_DUMP_BUCKET:?Set the bucket}
endpoint=${POSTGRES_DUMP_S3_ENDPOINT:?Set the S3 endpoint}
latest=$(aws s3 ls --endpoint-url "${endpoint}" --recursive "s3://${bucket}/dumps/" |
  awk '$4 ~ /^dumps\/[0-9]+T[0-9]+Z\/COMPLETE$/ { print $4 }' | LC_ALL=C sort | tail -n 1)
if [[ -z "${latest}" ]]; then
  printf 'No complete PostgreSQL dump found. Run the dump job before drilling.\n' >&2
  exit 1
fi

source="s3://${bucket}/${latest%/COMPLETE}"
stamp=${source##*/}
aws s3 cp --endpoint-url "${endpoint}" --only-show-errors "${source}/COMPLETE" "${work}/COMPLETE"
aws s3 cp --endpoint-url "${endpoint}" --only-show-errors "${source}/SHA256SUMS" "${work}/SHA256SUMS"
files=()
while IFS= read -r file; do
  if [[ "${file}" != roles.sql.age && ! "${file}" =~ ^[a-zA-Z_][a-zA-Z0-9_]*\.dump\.age$ ]]; then
    printf 'Invalid file name in PostgreSQL dump manifest for %s.\n' "${stamp}" >&2
    exit 1
  fi
  aws s3 cp --endpoint-url "${endpoint}" --only-show-errors "${source}/${file}" "${work}/${file}"
  files+=("${file}")
done <"${work}/COMPLETE"

if ((${#files[@]} == 0)) || ! (cd "${work}" && sha256sum -- "${files[@]}") | cmp -s "${work}/SHA256SUMS" -; then
  printf 'Checksum mismatch for PostgreSQL dump %s.\n' "${stamp}" >&2
  exit 1
fi

for file in "${files[@]}"; do
  if ! age --decrypt --identity "${key}" --output "${work}/${file%.age}" "${work}/${file}"; then
    printf 'Could not decrypt PostgreSQL dump %s with the key from 1Password vault backup.\n' "${stamp}" >&2
    exit 1
  fi
  rm "${work}/${file}"
done
rm "${key}"

shopt -s nullglob
dumps=("${work}/"*.dump)
if [[ ! -s "${work}/roles.sql" || ${#dumps[@]} -eq 0 ]]; then
  printf 'PostgreSQL dump %s needs a roles dump and at least one database dump.\n' "${stamp}" >&2
  exit 1
fi

container=$(docker create --pull=never --runtime runc --network none \
  --user 999:999 --cap-drop=ALL --security-opt=no-new-privileges:true \
  -e POSTGRES_PASSWORD=restore-drill shared-postgres:19 postgres \
  -c shared_preload_libraries=age,pg_textsearch)
docker start "${container}" >/dev/null

# Probe TCP to wait for the final server after the socket-only init server exits.
for ((attempt = 1; attempt <= 30; attempt++)); do
  if docker exec "${container}" pg_isready -h 127.0.0.1 -U postgres -d postgres >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
if ((attempt > 30)); then
  printf 'Scratch PostgreSQL did not become ready.\n' >&2
  exit 1
fi

# The scratch cluster already has the postgres role.
sed '/^CREATE ROLE postgres;$/d' "${work}/roles.sql" |
  docker exec -i "${container}" psql -Xq -U postgres -d postgres -v ON_ERROR_STOP=1

for dump in "${dumps[@]}"; do
  database=${dump##*/}
  database=${database%.dump}
  docker exec -i "${container}" pg_restore -U postgres --create --dbname=postgres \
    --exit-on-error <"${dump}"
  count=$(docker exec -i "${container}" psql -XqAt -U postgres --dbname="${database}" \
    -v ON_ERROR_STOP=1 <<'SQL'
SELECT coalesce(sum((xpath('/row/n/text()', query_to_xml(
  format('SELECT count(*) AS n FROM ONLY %I.%I', schemaname, tablename),
  false, true, '')))[1]::text::bigint), 0)
FROM pg_tables
WHERE schemaname NOT IN ('pg_catalog', 'information_schema');
SQL
  )
  if [[ ! "${count}" =~ ^[0-9]+$ ]]; then
    printf 'PostgreSQL dump %s did not return a row count for %s.\n' "${stamp}" "${database}" >&2
    exit 1
  fi
  printf 'backup=%s database=%s rows=%s\n' "${stamp}" "${database}" "${count}"
done
