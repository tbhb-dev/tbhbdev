#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail
umask 077

export DRILL_SOURCE=$1 DRILL_IMAGE=$2 DRILL_FIXTURE=$3
export DRILL_DOCKER
DRILL_DOCKER=$(command -v docker)
backup=$(cd "$(dirname "${BASH_SOURCE[0]}")/../backup" && pwd)
mkdir -p "${DRILL_FIXTURE}/bin" "${DRILL_FIXTURE}/bucket"

docker exec -i "${DRILL_SOURCE}" psql -Xq -U postgres -v ON_ERROR_STOP=1 <<'SQL'
CREATE ROLE restore_owner;
CREATE DATABASE restore_sample OWNER restore_owner;
\connect restore_sample
CREATE TABLE samples (id integer PRIMARY KEY);
INSERT INTO samples SELECT generate_series(1, 3);
-- Backups from when the server preloaded AGE have the extension in them. The
-- graph adds one row to ag_graph and two to ag_label.
CREATE EXTENSION age VERSION '1.8.0';
SET search_path = ag_catalog, public;
SELECT create_graph('restore_graph');
SQL

# Direct the production container and image names at the verifier's resources.
cat >"${DRILL_FIXTURE}/bin/docker" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
args=("$@")
for index in "${!args[@]}"; do
  case ${args[index]} in
    postgres-postgres-1) args[index]=${DRILL_SOURCE} ;;
    shared-postgres:19) args[index]=${DRILL_IMAGE} ;;
  esac
done
exec "${DRILL_DOCKER}" "${args[@]}"
SH

cat >"${DRILL_FIXTURE}/bin/op" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$*" == 'read op://backup/postgres-dump-key/private_key' ]] || exit 1
cat "${DRILL_FIXTURE}/identity"
SH

cat >"${DRILL_FIXTURE}/bin/aws" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
bucket=${DRILL_FIXTURE}/bucket
case $2 in
  ls)
    cd "${bucket}"
    printf '2026-01-01 00:00:00 1 %s\n' dumps/*/*
    ;;
  cp)
    from=${@: -2:1}
    to=${@: -1}
    if [[ ${from} == s3://bucket/* ]]; then
      cp "${bucket}/${from#s3://bucket/}" "${to}"
    else
      target=${bucket}/${to#s3://bucket/}
      mkdir -p "${target%/*}"
      cp "${from}" "${target}"
    fi
    ;;
  *) exit 1 ;;
esac
SH
chmod +x "${DRILL_FIXTURE}/bin/"*

age-keygen -o "${DRILL_FIXTURE}/identity"
recipient=$(age-keygen -y "${DRILL_FIXTURE}/identity")
export PATH="${DRILL_FIXTURE}/bin:${PATH}"
export POSTGRES_DUMP_BUCKET=bucket POSTGRES_DUMP_S3_ENDPOINT=fixture
export POSTGRES_DUMP_STATUS="${DRILL_FIXTURE}/status.json"
export AWS_ACCESS_KEY_ID=fixture AWS_SECRET_ACCESS_KEY=fixture
POSTGRES_DUMP_AGE_RECIPIENT=${recipient} "${backup}/postgres-dump.sh"
result=$("${backup}/restore-drill.sh")
printf '%s\n' "${result}"
grep -Eq '^backup=[0-9]{8}T[0-9]{6}Z database=restore_sample rows=6$' <<<"${result}"
