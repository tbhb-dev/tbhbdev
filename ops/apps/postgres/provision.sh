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
userlist_file="${PGBOUNCER_USERLIST_FILE:-${script_dir}/.secrets/pgbouncer_userlist}"
pgbouncer_gid="${PGBOUNCER_GID:-70}"

work_dir=$(mktemp -d)
tmp_userlist=""
cleanup() {
  rm -rf "${work_dir}"
  if [[ -n "${tmp_userlist}" ]]; then
    rm -f "${tmp_userlist}"
  fi
}
trap cleanup EXIT

vars_file="${work_dir}/vars.sql"
: >"${vars_file}"
chmod 0600 "${vars_file}"

ROLES=(
  temporal factory_owner factory_app factory_ro
  gateway_owner gateway_app gateway_ro
  graph_owner graph_app graph_ro
  exporter_postgres pgbouncer_auth
)

for role in "${ROLES[@]}"; do
  env_var="${role^^}_PASSWORD"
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

userlist_dir=$(dirname "${userlist_file}")
mkdir -p "${userlist_dir}"
chmod 0750 "${userlist_dir}"

tmp_userlist=$(mktemp "${userlist_dir}/.pgbouncer_userlist.XXXXXX")
chmod 0640 "${tmp_userlist}"
if [[ -f "${userlist_file}" ]]; then
  grep -Ev '^[[:space:]]*("pgbouncer_auth"|pgbouncer_auth)[[:space:]]' "${userlist_file}" >"${tmp_userlist}" || true
fi

pgbouncer_auth_escaped=${PGBOUNCER_AUTH_PASSWORD//\"/\"\"}
printf '"pgbouncer_auth" "%s"\n' "${pgbouncer_auth_escaped}" >>"${tmp_userlist}"

current_uid=$(id -u)
current_gids=$(id -G)
if [[ "${current_uid}" -eq 0 ]] || tr ' ' '\n' <<<"${current_gids}" | grep -qx "${pgbouncer_gid}"; then
  chgrp "${pgbouncer_gid}" "${userlist_dir}" "${tmp_userlist}"
fi

mv -f "${tmp_userlist}" "${userlist_file}"
tmp_userlist=""
