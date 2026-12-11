#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail

if [[ -n ${BUILD_RLOCATIONPATH:-} ]]; then
  build_script=${TEST_SRCDIR:?}/${BUILD_RLOCATIONPATH}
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
network_name="${container_name}"

config=$(POSTGRES_DATA_DIR=/tmp POSTGRES_LOG_DIR=/tmp docker compose \
  -f "${build_script%/*}/compose.yaml" config --no-env-resolution --format json)
exporter_image=$(jq -er '.services["postgres-exporter"].image' <<<"${config}")
pgdata=$(jq -er '.services.postgres.environment.PGDATA' <<<"${config}")
# Start the server with the preload list Compose runs, so the test reads it
# from compose.yaml and a missing preload entry fails below.
preload=$(jq -er '[.services.postgres.command[] | select(startswith("shared_preload_libraries="))] | first' <<<"${config}")

cleanup() {
  docker rm -fv "${exporter_name}" "${container_name}" >/dev/null 2>&1 || true
  docker network rm "${network_name}" >/dev/null 2>&1 || true
  docker image rm -f "${image_tag}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

SOURCE_COMMIT=${SOURCE_COMMIT:-ci-verify} "${build_script}" "${image_tag}"
docker network create --internal "${network_name}" >/dev/null

docker run -d \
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

psql_run <<'SQL'
CREATE ROLE exporter_postgres LOGIN PASSWORD 'verify-exporter';
GRANT pg_monitor TO exporter_postgres;
SQL

docker exec "${container_name}" pgbackrest version

docker run -d --name "${exporter_name}" \
  --network "${network_name}" --network-alias pg-exporter \
  --cap-drop=ALL --security-opt=no-new-privileges:true \
  -e 'DATA_SOURCE_URI=postgres:5432/postgres?sslmode=disable' \
  -e DATA_SOURCE_USER=exporter_postgres \
  -e DATA_SOURCE_PASS=verify-exporter \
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
