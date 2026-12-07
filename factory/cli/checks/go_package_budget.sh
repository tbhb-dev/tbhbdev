#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

runfiles=${RUNFILES_DIR:-$0.runfiles}
go_command=$runfiles/$1
metrics=$runfiles/$2
report=$runfiles/$3
shift 3

scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

export PATH="${go_command%/*}:$PATH"
export GOROOT=${go_command%/bin/*}
export GOTOOLCHAIN=local
export GOFLAGS=-mod=readonly

cd "${BUILD_WORKSPACE_DIRECTORY:?}"
for side in base head; do
  mkdir "$scratch/$side"
  git archive "$1" factory/cli | tar -xf - -C "$scratch/$side"
  "$metrics" "$scratch/$side/factory/cli" >"$scratch/$side.json"
  shift
done
"$report" --check-go "$scratch/base.json" "$scratch/head.json"
