#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail

app_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

wait_for() {
  for ((attempt = 0; attempt < 60; attempt++)); do
    if "$@"; then
      return
    fi
    sleep 1
  done
  printf 'Command never became ready: %s\n' "$*" >&2
  return 1
}

container_ip() {
  docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$1"
}

start_postgres() {
  docker run -d --name "$postgres" --network "$project" \
    --user 999:999 --cap-drop=ALL --security-opt=no-new-privileges:true \
    -e POSTGRES_PASSWORD=gate-superuser "$postgres_image"
  pg_address=$(container_ip "$postgres")
  wait_for docker exec "$postgres" pg_isready -q -h "$pg_address" -U postgres
  local major
  major=$(docker exec "$postgres" psql -U postgres -Atc "SELECT current_setting('server_version_num')::integer / 10000")
  if [[ "$major" != "$expected_major" ]]; then
    printf 'Expected Postgres %s, got %s\n' "$expected_major" "$major" >&2
    return 1
  fi
  docker exec -i "$postgres" psql -U postgres -v ON_ERROR_STOP=1 \
    -v temporal_password=gate-temporal <<'SQL'
SET password_encryption = 'scram-sha-256';
CREATE ROLE temporal LOGIN CREATEDB PASSWORD :'temporal_password';
CREATE ROLE temporal_visibility NOLOGIN;
GRANT temporal_visibility TO temporal;
SQL
}

start_server() {
  docker run -d --name "$server" --network "$project" \
    --cap-drop=ALL --security-opt=no-new-privileges:true \
    -v "$work_dir/dynamicconfig.yaml:/etc/temporal/config/dynamicconfig/docker.yaml:ro" \
    -e DB=postgres12 -e DB_PORT=5432 -e NUM_HISTORY_SHARDS=128 \
    -e "POSTGRES_SEEDS=$pg_address" -e POSTGRES_USER=temporal -e POSTGRES_PWD=gate-temporal \
    -e TEMPORAL_ALLOW_NO_AUTH=true "$server_image"
  temporal_address="$(container_ip "$server"):7233"
  wait_for temporal operator cluster health --command-timeout 2s
}

temporal() {
  docker run --rm --network "$project" --entrypoint temporal "$admin_image" \
    --address "$temporal_address" --namespace postgres19-gate "$@"
}

ping_is_visible() {
  temporal workflow list --query 'WorkflowId = "postgres19-ping" AND ExecutionStatus = "Completed"' \
    --output json | jq -e 'any(.[]; .execution.workflowId == "postgres19-ping")'
}

run_gate() (
  set -e
  local expected_major=$1
  work_dir=$(mktemp -d)
  project="temporal-pg$expected_major-$(basename "$work_dir" | tr '[:upper:]' '[:lower:]' | tr -d '.')"
  postgres="$project-postgres"
  server="$project-server"
  ping_image="$project:ping"

  trap '
    if [[ $? != 0 ]]; then
      docker logs "$server" >&2 || true
      docker logs "$postgres" >&2 || true
    fi
    docker rm -fv "$server" "$postgres" >/dev/null 2>&1 || true
    docker network rm "$project" >/dev/null 2>&1 || true
    docker image rm "$project:postgres" "$ping_image" >/dev/null 2>&1 || true
    rm -rf "$work_dir"
  ' EXIT

  # Read the deployment's image pins without resolving its inventory or secrets.
  config=$(docker compose -f "$app_dir/compose.yaml" --profile jobs config \
    --no-interpolate --no-env-resolution --format json)
  admin_image=$(jq -er '.services.schema.image' <<<"$config")
  server_image=$(jq -er '.services.temporal.image' <<<"$config")
  admin_image="docker.io/${admin_image#*/cache/dockerhub/}"
  server_image="docker.io/${server_image#*/cache/dockerhub/}"
  install -m 644 "$app_dir/dynamicconfig/docker.yaml" "$work_dir/dynamicconfig.yaml"

  if [[ "$expected_major" == 19 ]]; then
    postgres_image="$project:postgres"
    SOURCE_COMMIT=temporal-postgres19-gate "$app_dir/../postgres/build.sh" "$postgres_image"
  else
    postgres_image=postgres:18.7
  fi

  docker network create --internal "$project"
  start_postgres
  docker exec -i "$postgres" psql -U postgres -v ON_ERROR_STOP=1 <<'SQL'
CREATE DATABASE temporal OWNER temporal;
CREATE DATABASE temporal_visibility OWNER temporal_visibility;
SQL

  docker run --rm -i --network "$project" --entrypoint sh \
    -e "POSTGRES_SEEDS=$pg_address" -e POSTGRES_USER=temporal -e SQL_PASSWORD=gate-temporal \
    "$admin_image" -s <"$app_dir/schema-job.sh"

  install -Dm644 "$app_dir/tests/postgres19_ping.py" "$work_dir/ping/postgres19_ping.py"
  docker build --tag "$ping_image" -f - "$work_dir/ping" <"$app_dir/tests/postgres19-ping.Dockerfile"
  start_server
  temporal operator namespace create
  docker run --rm --network "$project" -e "TEMPORAL_ADDRESS=$temporal_address" "$ping_image"

  # Wait for visibility to catch up before dumping either database.
  wait_for ping_is_visible

  docker rm -fv "$server"
  for db in temporal temporal_visibility; do
    docker exec "$postgres" pg_dump -U postgres -Fc "$db" >"$work_dir/$db.dump"
  done
  docker rm -fv "$postgres"

  # Removing the first container with -v leaves the restored server a fresh volume.
  start_postgres
  for db in temporal temporal_visibility; do
    docker exec -i "$postgres" pg_restore -U postgres --create --exit-on-error \
      -d postgres <"$work_dir/$db.dump"
  done

  start_server
  temporal workflow show --workflow-id postgres19-ping --output json |
    jq -e 'any(.events[]; .eventType == "EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED")'
  ping_is_visible
)

# Capture the primary status outside the subshell so it still exits on errors.
set +e
run_gate 19
primary_status=$?
set -e
if ((primary_status == 0)); then
  exit 0
fi

printf 'Postgres 19 gate failed. Repeating on postgres:18.7.\n' >&2
run_gate 18
printf 'Postgres 18.7 passed. The shared Postgres 19 gate failed.\n' >&2
exit "$primary_status"
