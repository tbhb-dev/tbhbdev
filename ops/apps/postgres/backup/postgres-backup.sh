#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Ensure the pgBackRest stanza exists and run a full backup of the shared
# Postgres server, recording the run status on exit.
set -euo pipefail

container=postgres-postgres-1
status=${POSTGRES_DUMP_STATUS:?Set the status file path}
: "${PGBACKREST_REPO1_S3_BUCKET:?Set the S3 bucket}"
: "${PGBACKREST_REPO1_S3_ENDPOINT:?Set the S3 endpoint}"
: "${PGBACKREST_REPO1_S3_KEY:?Set the S3 key}"
: "${PGBACKREST_REPO1_S3_KEY_SECRET:?Set the S3 secret}"

record() {
  local code=$? now
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  printf '{"time":"%s","size":0,"exit_code":%d}\n' \
    "${now}" "${code}" >"${status}.tmp"
  mv -f "${status}.tmp" "${status}"
}
trap record EXIT

run_pgbackrest() {
  docker exec \
    -e PGBACKREST_REPO1_S3_BUCKET \
    -e PGBACKREST_REPO1_S3_ENDPOINT \
    -e PGBACKREST_REPO1_S3_KEY \
    -e PGBACKREST_REPO1_S3_KEY_SECRET \
    "${container}" pgbackrest --stanza=main "$@"
}

run_pgbackrest stanza-create
run_pgbackrest backup --type=full
