#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Usage: gft_lint_test.sh CUE SCHEMA LINT [--tree=FILE | --state-variables=FILE |
#        --fault-tree=FILE | --expect=COUNT=N]...
# Each path is a runfiles path.
set -euo pipefail

cue=$TEST_SRCDIR/$1 schema=$TEST_SRCDIR/$2 lint=$TEST_SRCDIR/$3
shift 3
export CUE_CACHE_DIR="${TEST_TMPDIR:?}/cue"

vet() {
  "$cue" vet -c -d "$1" "$schema" "$2"
}

args=()
for arg in "$@"; do
  flag=${arg%%=*} file=$TEST_SRCDIR/${arg#*=}
  case $flag in
  --tree) vet '#Fragment' "$file" ;;
  --state-variables) vet '#Registry' "$file" ;;
  --fault-tree) vet '#FaultTree' "$file" ;;
  *) args+=("$arg") && continue ;;
  esac
  args+=("$flag=$file")
done

exec "$lint" "${args[@]}"
