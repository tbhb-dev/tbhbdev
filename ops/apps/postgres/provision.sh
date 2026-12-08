#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Apply shared Postgres provisioning with passwords injected at apply time
# (for example via `op run --env-file=provision.env -- ./provision.sh`).
set -euo pipefail

script_path=$(readlink -f "${BASH_SOURCE[0]}")
script_dir=$(cd "$(dirname "${script_path}")" && pwd)
sql_file="${script_dir}/provision.sql"

work_dir=$(mktemp -d)
cleanup() {
  rm -rf "${work_dir}"
}
trap cleanup EXIT

vars_file="${work_dir}/vars.sql"
: >"${vars_file}"
chmod 0600 "${vars_file}"

ROLES=(
  "temporal:TEMPORAL_PASSWORD"
  "factory_owner:FACTORY_OWNER_PASSWORD"
  "factory_app:FACTORY_APP_PASSWORD"
  "factory_ro:FACTORY_RO_PASSWORD"
  "gateway_owner:GATEWAY_OWNER_PASSWORD"
  "gateway_app:GATEWAY_APP_PASSWORD"
  "gateway_ro:GATEWAY_RO_PASSWORD"
  "graph_owner:GRAPH_OWNER_PASSWORD"
  "graph_app:GRAPH_APP_PASSWORD"
  "graph_ro:GRAPH_RO_PASSWORD"
  "exporter_postgres:EXPORTER_POSTGRES_PASSWORD"
  "pgbouncer_auth:PGBOUNCER_AUTH_PASSWORD"
)

for entry in "${ROLES[@]}"; do
  role=${entry%%:*}
  env_var=${entry#*:}
  secret=${!env_var:-}
  if [[ -z "${secret}" ]]; then
    echo "Missing required password environment variable: ${env_var}" >&2
    exit 1
  fi
  if [[ "${secret}" == op://* ]]; then
    echo "Unresolved vault reference in ${env_var}; run under op run." >&2
    exit 1
  fi
  escaped=${secret//\'/\'\'}
  printf "\\set %s_password '%s'\n" "${role}" "${escaped}" >>"${vars_file}"
done

run_psql() {
  if [[ -n "${POSTGRES_CONTAINER:-}" ]]; then
    docker exec -i "${POSTGRES_CONTAINER}" psql -U "${PGUSER:-postgres}" -v ON_ERROR_STOP=1
  else
    psql -v ON_ERROR_STOP=1
  fi
}

cat "${vars_file}" "${sql_file}" | run_psql
