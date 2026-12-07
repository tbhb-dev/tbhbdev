#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

export RUNFILES_DIR=${RUNFILES_DIR:-$0.runfiles}
go_command=$RUNFILES_DIR/$1
metrics=$RUNFILES_DIR/$2
report=$RUNFILES_DIR/$3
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
