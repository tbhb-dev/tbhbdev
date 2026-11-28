#!/bin/sh
# Create, initialize, and update the Temporal Postgres schemas. Safe to repeat.
set -eu

host=${POSTGRES_SEEDS:?Set POSTGRES_SEEDS}
port=${DB_PORT:-5432}
user=${POSTGRES_USER:?Set POSTGRES_USER}
SQL_PASSWORD=${SQL_PASSWORD:-${POSTGRES_PWD:?Set SQL_PASSWORD or POSTGRES_PWD}}
export SQL_PASSWORD

run_tool() {
  tool_db=$1
  shift
  temporal-sql-tool --plugin postgres12 --ep "$host" -p "$port" -u "$user" --db "$tool_db" "$@"
}

migrate_db() {
  db=$1
  schema_dir="/etc/temporal/schema/postgresql/v12/$2/versioned"

  if output=$(run_tool "$db" create 2>&1); then
    [ -z "$output" ] || printf '%s\n' "$output"
    run_tool "$db" setup-schema -v 0.0
    run_tool "$db" update-schema -d "$schema_dir"
    return
  fi

  case $output in
  *'already exists'*) ;;
  *)
    printf '%s\n' "$output" >&2
    exit 1
    ;;
  esac

  if output=$(run_tool "$db" update-schema -d "$schema_dir" 2>&1); then
    [ -z "$output" ] || printf '%s\n' "$output"
    return
  fi

  case $output in
  *'schema_version'*'does not exist'*)
    run_tool "$db" setup-schema -v 0.0
    run_tool "$db" update-schema -d "$schema_dir"
    ;;
  *)
    printf '%s\n' "$output" >&2
    exit 1
    ;;
  esac
}

migrate_db temporal temporal
migrate_db temporal_visibility visibility
