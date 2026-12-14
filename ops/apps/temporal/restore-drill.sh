#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail

if [[ $# != 2 ]]; then
  printf 'Usage: %s DUMP_DIRECTORY AGE_IDENTITY\n' "$0" >&2
  exit 2
fi
dump_dir=$1
identity=$2
app_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/temporal-restore-XXXXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

manifest="$dump_dir/SHA256SUMS"
if [[ ! -r "$manifest" ]]; then
  printf 'Missing checksum manifest: %s\n' "$manifest" >&2
  exit 1
fi
dumps=(roles.sql temporal.dump temporal_visibility.dump)
for dump in "${dumps[@]}"; do
  file="$dump.age"
  # The nightly manifest also covers databases outside this drill.
  expected=$(awk -v file="$file" '$2 == file { print $1 "  " $2 }' "$manifest")
  if ! actual=$(cd "$dump_dir" && sha256sum "$file") || [[ "$actual" != "$expected" ]]; then
    printf 'Missing or mismatched checksum for %s\n' "$file" >&2
    exit 1
  fi
done
for dump in "${dumps[@]}"; do
  age --decrypt --identity "$identity" --output "$work/$dump" "$dump_dir/$dump.age"
done

# Reuse the deployment's image pins without loading its environment or secrets.
config=$(docker compose -f "$app_dir/compose.yaml" --profile jobs config \
  --no-interpolate --no-env-resolution --format json)
admin_image=$(jq -er '.services.schema.image' <<<"$config")
server_image=$(jq -er '.services.temporal.image' <<<"$config")
admin_image="docker.io/${admin_image#*/cache/dockerhub/}"
server_image="docker.io/${server_image#*/cache/dockerhub/}"

project=${work##*/}
postgres="$project-postgres"
server="$project-server"
docker network create --internal --opt com.docker.network.bridge.gateway_mode_ipv4=isolated "$project" >/dev/null
trap '
  rm -rf "$work"
  docker rm -fv "$server" "$postgres" >/dev/null 2>&1 || true
  docker network rm "$project" >/dev/null 2>&1 || true
' EXIT

wait_for() {
  for ((attempt = 0; attempt < 60; attempt++)); do
    if "$@"; then
      return
    fi
    sleep 1
  done
  printf 'Timed out waiting for %s\n' "$*" >&2
  return 1
}

# Use a fresh cluster with a bootstrap role absent from the roles dump.
postgres_password=$(openssl rand -hex 24)
temporal_password=$(openssl rand -hex 24)
docker run -d --name "$postgres" --network "$project" \
  -e POSTGRES_USER=restore_drill -e POSTGRES_DB=postgres \
  -e "POSTGRES_PASSWORD=$postgres_password" postgres:19 >/dev/null
wait_for docker exec "$postgres" pg_isready -q -h 127.0.0.1 -U restore_drill -d postgres

scratch_psql() {
  docker exec -i "$postgres" psql -Xq -U restore_drill -d postgres -v ON_ERROR_STOP=1 "$@"
}

scratch_psql <"$work/roles.sql"
scratch_psql -v "temporal_password=$temporal_password" <<'SQL'
SET password_encryption = 'scram-sha-256';
ALTER ROLE temporal PASSWORD :'temporal_password';
SQL

for db in temporal temporal_visibility; do
  docker exec -i "$postgres" pg_restore -U restore_drill --create --exit-on-error \
    -d postgres <"$work/$db.dump"
done

docker run -d --name "$server" --network "$project" \
  -v "$app_dir/dynamicconfig/docker.yaml:/etc/temporal/config/dynamicconfig/docker.yaml:ro" \
  -e DB=postgres12 -e DB_PORT=5432 -e NUM_HISTORY_SHARDS=128 \
  -e "POSTGRES_SEEDS=$postgres" -e POSTGRES_USER=temporal -e "POSTGRES_PWD=$temporal_password" \
  -e TEMPORAL_ALLOW_NO_AUTH=true "$server_image" >/dev/null

temporal() {
  docker run --rm --network "$project" --entrypoint temporal "$admin_image" \
    --address "$server:7233" "$@"
}

wait_for temporal operator cluster health --command-timeout 2s >/dev/null 2>&1 || {
  printf 'Temporal did not become ready.\n' >&2
  exit 1
}
if ! temporal workflow list --namespace factory --command-timeout 15s --limit 1 --output json |
  jq -e 'type == "array" and any(.[]; .execution.workflowId | strings | length > 0)' >/dev/null; then
  printf 'Could not verify a restored workflow in the factory namespace.\n' >&2
  exit 1
fi
printf 'Verified a restored workflow in the factory namespace.\n'
