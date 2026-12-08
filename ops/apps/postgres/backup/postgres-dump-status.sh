#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Run by ExecStopPost of postgres-dump.service. postgres-dump.sh records its
# own runs, but it never starts when op run cannot resolve the credentials, so
# a failed unit would leave the last good status behind. When the unit did not
# succeed, record the failure in the same shape as postgres-dump.sh.
set -euo pipefail

status=${POSTGRES_DUMP_STATUS:?Set the status file path}

if [[ ${SERVICE_RESULT:-} == success ]]; then
  exit 0
fi

# EXIT_STATUS is a signal name or empty when the process did not exit.
code=${EXIT_STATUS:-}
if [[ ! ${code} =~ ^[0-9]+$ ]] || ((10#${code} == 0)); then
  code=1
fi

mkdir -p "$(dirname "${status}")"
now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
printf '{"time":"%s","size":0,"exit_code":%d}\n' \
  "${now}" "$((10#${code}))" >"${status}.tmp"
mv -f "${status}.tmp" "${status}"
