#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Ensure the pgBackRest stanza exists, verify archiving, and run a full backup.
set -euo pipefail

container=postgres-postgres-1
status=${POSTGRES_PGBACKREST_STATUS:?Set the status file path}

record() {
  local code=$? now
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  mkdir -p "$(dirname "${status}")"
  printf '{"time":"%s","exit_code":%d}\n' \
    "${now}" "${code}" >"${status}.tmp"
  mv -f "${status}.tmp" "${status}"
}
trap record EXIT

docker exec "${container}" pgbackrest --stanza=main stanza-create
docker exec "${container}" pgbackrest --stanza=main check
docker exec "${container}" pgbackrest --stanza=main --type=full backup
