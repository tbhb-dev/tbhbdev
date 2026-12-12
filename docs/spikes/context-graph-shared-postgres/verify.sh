#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail

scratch=$(mktemp -d)
container=
trap '
  docker rm -fv "$container" >/dev/null 2>&1 || true
  rm -rf "$scratch"
' EXIT

container=$(docker run --detach --rm --network none \
  -e POSTGRES_PASSWORD=spike-postgres \
  -e POSTGRES_HOST_AUTH_METHOD=scram-sha-256 \
  shared-postgres:graph-spike)

for ((attempt = 1; attempt <= 30; attempt++)); do
  if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
if ((attempt > 30)); then
  docker logs "$container" >&2
  exit 1
fi

for role in temporal factory_owner factory_app factory_ro gateway_owner gateway_app \
  gateway_ro graph_owner graph_app graph_ro exporter_postgres pgbouncer_auth; do
  export "${role^^}_PASSWORD=spike-$role"
done
POSTGRES_CONTAINER="$container" PGUSER=postgres PGBOUNCER_USERLIST_FILE="$scratch/userlist" \
  ops/apps/postgres/provision.sh >/dev/null

psql_as() {
  local role=$1
  shift
  docker exec -i -e "PGPASSWORD=spike-$role" "$container" \
    psql -X -qAt -F '|' -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$role" -d graph "$@"
}

psql_as graph_app <<'SQL'
SELECT current_setting('server_version'), session_user, current_database();
SELECT extname, extversion FROM pg_extension WHERE extname IN ('age', 'pg_textsearch') ORDER BY 1;
SQL

denied() {
  local expected=$1
  shift
  local output
  if output=$(psql_as "$@" 2>&1); then
    echo "Expected failure: $expected" >&2
    exit 1
  fi
  printf '%s\n' "$output"
  grep -Fq "$expected" <<<"$output"
}

denied 'permission denied for schema ag_catalog' graph_owner \
  -c "SELECT ag_catalog.create_graph('spike');"

psql_as postgres -c 'GRANT USAGE ON SCHEMA ag_catalog TO graph_owner, graph_app;'
psql_as graph_owner <<'SQL'
SELECT create_graph('spike');
SELECT create_vlabel('spike', 'Document');
SELECT create_elabel('spike', 'LINKS_TO');
CREATE TABLE public.documents (id int PRIMARY KEY, content text NOT NULL);
CREATE INDEX documents_content_idx ON public.documents USING bm25 (content) WITH (text_config = 'english');
SQL

load_sql=$(cat <<'SQL'
BEGIN;
SELECT * FROM cypher('spike', $$
  CREATE (:Document {id: 1})-[:LINKS_TO]->(:Document {id: 2})
$$) AS (result agtype);
INSERT INTO public.documents VALUES (1, 'database system'), (2, 'graph query language');
COMMIT;
SQL
)
denied 'permission denied for schema spike' graph_app -c "$load_sql"

psql_as graph_owner <<'SQL'
GRANT USAGE ON SCHEMA spike TO graph_app;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA spike TO graph_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA spike TO graph_app;
SQL

psql_as graph_app -c "$load_sql"

answer=$(psql_as graph_app <<'SQL'
SELECT session_user, current_database(), rolsuper FROM pg_roles WHERE rolname = session_user;
SELECT * FROM cypher('spike', $$
  MATCH (a:Document)-[:LINKS_TO]->(b:Document) RETURN a.id, b.id
$$) AS (source agtype, target agtype);
SELECT id FROM public.documents ORDER BY content <@> 'database system' LIMIT 1;
SQL
)
diff -u <(printf '%s\n' 'graph_app|graph|f' '1|2' '1') - <<<"$answer"
printf '%s\n' "$answer"

denied 'permission denied for database "factory"' graph_app -d factory -c 'SELECT 1;'
