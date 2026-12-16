#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail

if [[ -n ${BUILD_RLOCATIONPATH:-} ]]; then
  build_script=${TEST_SRCDIR:?}/${BUILD_RLOCATIONPATH}
  age_tool=${TEST_SRCDIR:?}/${AGE_RLOCATIONPATH:?}
  export PATH="${age_tool%/*}:${PATH}"
else
  script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
  if [[ -x "${script_dir}/build.sh" ]]; then
    build_script="${script_dir}/build.sh"
  elif [[ -x "${script_dir}/apps/postgres/build.sh" ]]; then
    build_script="${script_dir}/apps/postgres/build.sh"
  else
    echo "build.sh not found relative to ${script_dir}" >&2
    exit 1
  fi
fi
suffix="${RANDOM:-0}-$$"
image_tag="shared-postgres-ci:${suffix}"
container_name="shared-postgres-ci-${suffix}"
exporter_name="${container_name}-exporter"
pgbouncer_name="${container_name}-pgbouncer"
network_name="${container_name}"

config=$(REGISTRY_CACHE_HOST=registry.example.invalid POSTGRES_DATA_DIR=/tmp POSTGRES_LOG_DIR=/tmp docker compose \
  -f "${build_script%/*}/compose.yaml" config --no-env-resolution --format json)
exporter_image=$(jq -er '.services["postgres-exporter"].image' <<<"${config}")
pgbouncer_image=$(jq -er '.services.pgbouncer.image' <<<"${config}")
# This CI test pulls the same digests from public registries.
exporter_image="quay.io/${exporter_image#*/cache/quay/}"
pgbouncer_image="docker.io/${pgbouncer_image#*/cache/dockerhub/}"
pgdata=$(jq -er '.services.postgres.environment.PGDATA' <<<"${config}")
# Start the server with the preload list Compose runs, so the test reads it
# from compose.yaml and a missing preload entry fails below.
preload=$(jq -er '[.services.postgres.command[] | select(startswith("shared_preload_libraries="))] | first' <<<"${config}")
archive_command=$(jq -er '[.services.postgres.command[] | select(startswith("archive_command="))] | first' <<<"${config}")
scratch=$(mktemp -d)

cleanup() {
  docker rm -fv "${pgbouncer_name}" "${exporter_name}" "${container_name}" >/dev/null 2>&1 || true
  docker network rm "${network_name}" >/dev/null 2>&1 || true
  docker image rm -f "${image_tag}" >/dev/null 2>&1 || true
  rm -rf "${scratch}"
}
trap cleanup EXIT

SOURCE_COMMIT=${SOURCE_COMMIT:-ci-verify} "${build_script}" "${image_tag}"
docker network create --internal "${network_name}" >/dev/null

docker run -d \
  --runtime runc \
  --name "${container_name}" \
  --network "${network_name}" --network-alias postgres \
  --user 999:999 \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  -e PGDATA="${pgdata}" \
  -e POSTGRES_PASSWORD=verify-postgres \
  "${image_tag}" postgres -c "${preload}" >/dev/null

ready=0
for _ in $(seq 1 30); do
  if docker exec "${container_name}" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "${ready}" -ne 1 ]]; then
  docker logs "${container_name}" >&2 || true
  echo "Postgres did not become ready in time." >&2
  exit 1
fi

major=$(docker exec "${container_name}" psql -U postgres -Atc "SELECT current_setting('server_version_num')::integer / 10000")
if [[ "${major}" != 19 ]]; then
  printf 'Expected Postgres 19, got %s\n' "${major}" >&2
  exit 1
fi

# Each block runs in a fresh session as postgres. There is no LOAD, so a
# library missing from shared_preload_libraries fails the block.
psql_run() {
  docker exec -i "${container_name}" psql -U postgres -v ON_ERROR_STOP=1 -qAt -F '|' "$@"
}

fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

bash "${build_script%/*}/tests/restore-drill-smoke.sh" "${container_name}" "${image_tag}" "${scratch}/restore"
psql_run -c 'DROP DATABASE restore_sample' -c 'DROP ROLE restore_owner'

extensions=$(psql_run <<'SQL'
CREATE DATABASE scratch;
\connect scratch
CREATE EXTENSION vector VERSION '1.0.0';
CREATE EXTENSION pg_textsearch VERSION '1.6.1';
CREATE EXTENSION age VERSION '1.8.0';
CREATE EXTENSION vectorscale VERSION '0.9.2-dev';
SELECT extname, extversion FROM pg_extension ORDER BY 1;
SQL
)
printf '%s\n' "${extensions}"
for expected in 'age|1.8.0' 'pg_textsearch|1.6.1' 'vector|1.0.0' 'vectorscale|0.9.2-dev'; do
  grep -Fxq "${expected}" <<<"${extensions}" || fail "Missing extension ${expected}."
done

# pgvector: an HNSW index and a nearest-neighbor query that uses it.
vector=$(psql_run -d scratch <<'SQL'
CREATE TABLE items (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, embedding vector(3) NOT NULL);
INSERT INTO items (embedding) SELECT ARRAY[random(), random(), random()]::vector FROM generate_series(1, 5000);
CREATE INDEX items_embedding_idx ON items USING hnsw (embedding vector_l2_ops);
SET enable_seqscan = off;
EXPLAIN (COSTS OFF) SELECT id FROM items ORDER BY embedding <-> '[0.5,0.5,0.5]' LIMIT 5;
SELECT count(*) FROM (SELECT id FROM items ORDER BY embedding <-> '[0.5,0.5,0.5]' LIMIT 5) s;
SQL
)
printf '%s\n' "${vector}"
grep -Fq 'items_embedding_idx' <<<"${vector}" || fail "The vector plan does not use items_embedding_idx."
last=$(tail -n 1 <<<"${vector}")
[[ "${last}" == 5 ]] || fail "The vector query did not return 5 rows."

# pgvectorscale: a DiskANN index built on 5000 rows, more rows inserted, and a
# nearest-neighbor query that uses the index.
scale=$(psql_run -d scratch <<'SQL'
CREATE TABLE scale_items (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, embedding vector(3) NOT NULL);
INSERT INTO scale_items (embedding) SELECT ARRAY[random(), random(), random()]::vector FROM generate_series(1, 5000);
CREATE INDEX scale_embedding_idx ON scale_items USING diskann (embedding vector_cosine_ops);
INSERT INTO scale_items (embedding) SELECT ARRAY[random(), random(), random()]::vector FROM generate_series(1, 500);
SET enable_seqscan = off;
EXPLAIN (COSTS OFF) SELECT id FROM scale_items ORDER BY embedding <=> '[0.5,0.5,0.5]' LIMIT 5;
SELECT count(*) FROM (SELECT id FROM scale_items ORDER BY embedding <=> '[0.5,0.5,0.5]' LIMIT 5) s;
SQL
)
printf '%s\n' "${scale}"
grep -Fq 'scale_embedding_idx' <<<"${scale}" || fail "The vectorscale plan does not use scale_embedding_idx."
last=$(tail -n 1 <<<"${scale}")
[[ "${last}" == 5 ]] || fail "The vectorscale query did not return 5 rows."

# pg_textsearch: a BM25 index and a ranked search.
text=$(psql_run -d scratch <<'SQL'
CREATE TABLE documents (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, content text NOT NULL);
INSERT INTO documents (content) VALUES ('postgres database system'), ('graph query language'), ('vector search index'), ('the database stores rows');
CREATE INDEX documents_content_idx ON documents USING bm25 (content) WITH (text_config = 'english');
SELECT id FROM documents ORDER BY content <@> 'database system' LIMIT 1;
SQL
)
printf '%s\n' "${text}"
last=$(tail -n 1 <<<"${text}")
[[ "${last}" == 1 ]] || fail "The text search did not rank document 1 first."

# AGE: search_path is set in this session only.
graph=$(psql_run -d scratch <<'SQL'
SET search_path = ag_catalog, "$user", public;
SELECT create_graph('scratch_graph');
SELECT * FROM cypher('scratch_graph', $$ CREATE (:Person {name: 'a'})-[:KNOWS]->(:Person {name: 'b'}) $$) AS (v agtype);
SELECT * FROM cypher('scratch_graph', $$ MATCH (a:Person)-[:KNOWS]->(b) RETURN a.name, b.name $$) AS (a agtype, b agtype);
SQL
)
printf '%s\n' "${graph}"
last=$(tail -n 1 <<<"${graph}")
rows=$(grep -Fxc '"a"|"b"' <<<"${graph}" || true)
if [[ "${last}" != '"a"|"b"' || "${rows}" != 1 ]]; then
  fail "The graph query did not return one row of \"a\" and \"b\"."
fi

docker exec "${container_name}" pgbackrest version
bash "${build_script%/*}/tests/pgbackrest-smoke.sh" "${image_tag}" "${pgdata}" "${preload}" "${archive_command}" "${scratch}/pgbackrest"

# Verify provisioning twice on the image, then connect as an app through PgBouncer.
snapshot_state() {
  docker exec -i "${container_name}" psql -U postgres -At -v ON_ERROR_STOP=1 <<'SQL' || return
SELECT datname, pg_catalog.pg_get_userbyid(datdba), COALESCE(datacl::text, '')
FROM pg_database
WHERE datname IN ('temporal', 'temporal_visibility', 'factory', 'gateway', 'graph')
ORDER BY datname;

SELECT rolname, rolcanlogin, rolcreatedb, rolcreaterole, rolsuper, rolconnlimit, rolpassword
FROM pg_authid
WHERE rolname IN (
  'temporal', 'temporal_visibility', 'factory_owner', 'factory_app', 'factory_ro',
  'gateway_owner', 'gateway_app', 'gateway_ro', 'graph_owner', 'graph_app', 'graph_ro',
  'exporter_postgres', 'pgbouncer_auth'
)
ORDER BY rolname;

SELECT r.rolname, d.datname, s.setconfig
FROM pg_db_role_setting s
JOIN pg_roles r ON r.oid = s.setrole
LEFT JOIN pg_database d ON d.oid = s.setdatabase
ORDER BY r.rolname, d.datname;
SQL
  for database in postgres temporal temporal_visibility factory gateway graph; do
    docker exec "${container_name}" psql -U postgres -d "${database}" -At -v ON_ERROR_STOP=1 -c \
      "SELECT 'extension', current_database(), oid, extname, extversion FROM pg_extension ORDER BY extname;" || return
  done
}

# Run SQL on a client database as the given role over the local trust socket.
psql_as() {
  local role=$1 db=$2
  shift 2
  psql_run -U "${role}" -d "${db}" "$@"
}

# Run SQL that must be refused; fail when it succeeds.
expect_denied() {
  if psql_as "$@" >/dev/null 2>&1; then
    echo "Expected denial for: $*" >&2
    exit 1
  fi
}

check_client_grants() {
  local client=$1 table=$2 owner="${1}_owner" app="${1}_app" ro="${1}_ro"
  psql_as "${app}" "${client}" -c "INSERT INTO ${table} (id) VALUES (1)" >/dev/null
  psql_as "${app}" "${client}" -c "UPDATE ${table} SET id = 2" >/dev/null
  local seen can_insert
  seen=$(psql_as "${ro}" "${client}" -c "SELECT id FROM ${table}")
  [[ "${seen}" == 2 ]]
  # The read-only role has no write privilege, not merely a read-only session.
  can_insert=$(psql_as postgres "${client}" -c \
    "SELECT has_table_privilege('${ro}', '${table}', 'INSERT')")
  [[ "${can_insert}" == f ]]
  expect_denied "${ro}" "${client}" -c "INSERT INTO ${table} (id) VALUES (3)"
  expect_denied "${app}" "${client}" -c "CREATE TABLE ${table}_denied (id int)"
  psql_as "${owner}" "${client}" -c "DROP TABLE ${table}"
}

export POSTGRES_CONTAINER="${container_name}" PGUSER=postgres
export PGBOUNCER_USERLIST_FILE="${scratch}/secrets/userlist.txt"
for role in temporal factory_owner factory_app factory_ro gateway_owner gateway_app \
  gateway_ro graph_owner graph_app graph_ro exporter_postgres pgbouncer_auth; do
  export "${role^^}_PASSWORD=verify-${role}"
done

"${build_script%/*}/provision.sh"
first_snapshot=$(snapshot_state)
for client in factory gateway graph; do
  # A table created after provisioning gets the default privileges.
  psql_as "${client}_owner" "${client}" -c "CREATE TABLE public.new_table (id int)" >/dev/null
  check_client_grants "${client}" public.new_table
  # A table created before provisioning ran gets the grants from the next run.
  psql_as "${client}_owner" "${client}" -c "CREATE TABLE public.old_table (id int)" >/dev/null
  psql_as "${client}_owner" "${client}" \
    -c "REVOKE ALL ON public.old_table FROM ${client}_app, ${client}_ro" >/dev/null
done
"${build_script%/*}/provision.sh"
for client in factory gateway graph; do
  check_client_grants "${client}" public.old_table
done
second_snapshot=$(snapshot_state)
diff -u <(printf '%s\n' "${first_snapshot}") <(printf '%s\n' "${second_snapshot}")

extensions=$(awk -F'|' '$1 == "extension" && $4 != "plpgsql" {print $2 "|" $4 "|" $5}' <<<"${first_snapshot}")
diff -u <(printf '%s\n' 'factory|age|1.8.0' 'graph|age|1.8.0' 'graph|pg_textsearch|1.6.1') \
  <(printf '%s\n' "${extensions}")

# Supply schema access as a test fixture. Graph schema grants belong to graph setup.
docker exec -i -e 'PGOPTIONS=-c search_path=ag_catalog' "${container_name}" \
  psql -U postgres -d graph -v ON_ERROR_STOP=1 <<'SQL'
SELECT create_graph('provisioning_probe');
GRANT USAGE ON SCHEMA ag_catalog TO graph_app;
SQL

# Compose escapes dollars when serializing the config. Docker env files use literal dollars.
jq -er '.services.pgbouncer.environment | to_entries[] | "\(.key)=\(.value | gsub("\\$\\$"; "$"))"' \
  <<<"${config}" >"${scratch}/pgbouncer.env"
# The secret is synthetic and its parent directory is private. Let UID 70 read the bind mount.
chmod 0644 "${PGBOUNCER_USERLIST_FILE}"
docker run -d --runtime runc --name "${pgbouncer_name}" \
  --network "${network_name}" --network-alias pgbouncer \
  --user 70:70 --cap-drop=ALL --security-opt=no-new-privileges:true \
  --env-file "${scratch}/pgbouncer.env" \
  --mount "type=bind,src=${PGBOUNCER_USERLIST_FILE},dst=/etc/pgbouncer/userlist.txt,readonly" \
  "${pgbouncer_image}" >/dev/null

for ((attempt = 1; attempt <= 30; attempt++)); do
  if docker exec "${container_name}" pg_isready -h pgbouncer -p 6432 >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
if ((attempt > 30)); then
  docker logs "${pgbouncer_name}" >&2
  echo "PgBouncer did not become ready in time." >&2
  exit 1
fi

answer=$(docker exec -i -e "PGPASSWORD=${GRAPH_APP_PASSWORD}" "${container_name}" \
  psql -h pgbouncer -p 6432 -U graph_app -d graph -At -v ON_ERROR_STOP=1 <<'SQL'
SELECT current_user, answer
FROM cypher('provisioning_probe', $$ RETURN 42 $$) AS (answer agtype);
SQL
)
diff -u <(printf '%s\n' 'graph_app|42') <(printf '%s\n' "${answer}")

docker run -d --runtime runc --name "${exporter_name}" \
  --network "${network_name}" --network-alias pg-exporter \
  --cap-drop=ALL --security-opt=no-new-privileges:true \
  -e 'DATA_SOURCE_URI=postgres:5432/postgres?sslmode=disable' \
  -e DATA_SOURCE_USER=exporter_postgres \
  -e "DATA_SOURCE_PASS=${EXPORTER_POSTGRES_PASSWORD}" \
  "${exporter_image}" >/dev/null

for ((attempt = 1; attempt <= 30; attempt++)); do
  if docker exec "${container_name}" timeout 5 bash -ec '
    exec 3<>/dev/tcp/pg-exporter/9187
    printf "GET /metrics HTTP/1.0\r\n\r\n" >&3
    cat <&3
  ' | grep -Fx 'pg_up 1'; then
    break
  fi
  sleep 1
done

if ((attempt > 30)); then
  docker logs "${exporter_name}" >&2 || true
  echo "Postgres exporter did not report pg_up 1." >&2
  exit 1
fi
