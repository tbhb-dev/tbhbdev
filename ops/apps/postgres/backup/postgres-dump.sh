#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Dump every client database and the roles of the shared Postgres server and
# encrypt each dump on the host with the public age recipient, then upload it
# to the dumps/ prefix of the RustFS bucket. Publish the checksum manifest
# after all encrypted dumps have uploaded, then publish the completion marker.
# Only the recipient is on the host, so reading an uploaded dump needs the
# private key. The status file records the time, the total size and the exit
# code of every run; a failed dump or upload fails the run.
set -euo pipefail

container=postgres-postgres-1
status=${POSTGRES_DUMP_STATUS:?Set the status file path}
bucket=${POSTGRES_DUMP_BUCKET:?Set the bucket}
endpoint=${POSTGRES_DUMP_S3_ENDPOINT:?Set the S3 endpoint}
recipient=${POSTGRES_DUMP_AGE_RECIPIENT:?Set the age recipient}
: "${AWS_ACCESS_KEY_ID:?Set the access key}" "${AWS_SECRET_ACCESS_KEY:?Set the secret key}"

work=$(mktemp -d)
total=0

record() {
  local code=$? now
  rm -rf "${work}"
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  printf '{"time":"%s","size":%d,"exit_code":%d}\n' \
    "${now}" "${total}" "${code}" >"${status}.tmp"
  mv -f "${status}.tmp" "${status}"
}
trap record EXIT

stamp=$(date -u +%Y%m%dT%H%M%SZ)

upload() {
  local name=$1 file="${work}/$1"
  local size
  size=$(stat -c %s "${file}")
  total=$((total + size))
  aws s3 cp --endpoint-url "${endpoint}" --only-show-errors \
    "${file}" "s3://${bucket}/dumps/${stamp}/${name}"
}

encrypt_and_upload() {
  local name=$1 file="${work}/$1"
  age --recipient "${recipient}" --output "${file}.age" "${file}"
  rm -f "${file}"
  (cd "${work}" && sha256sum "${name}.age") >>"${work}/SHA256SUMS"
  upload "${name}.age"
  printf '%s.age\n' "${name}" >>"${work}/COMPLETE"
}

docker exec "${container}" pg_dumpall -U postgres --roles-only >"${work}/roles.sql"
encrypt_and_upload roles.sql

databases=$(docker exec "${container}" psql -U postgres -At \
  -c "SELECT datname FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres'")
for database in ${databases}; do
  docker exec "${container}" pg_dump -U postgres --format=custom "${database}" \
    >"${work}/${database}.dump"
  encrypt_and_upload "${database}.dump"
done
upload SHA256SUMS

# Publish the completion marker last. A failed run must leave it absent.
aws s3 cp --endpoint-url "${endpoint}" --only-show-errors \
  "${work}/COMPLETE" "s3://${bucket}/dumps/${stamp}/COMPLETE"
