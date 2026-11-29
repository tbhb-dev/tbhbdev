#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# A linked worktree has its own .bazel_env. Without a fresh one, a commit runs
# the main checkout's tools against this worktree's configs.
shim=$1
config=$2
label=$3

git_dir=$(git rev-parse --path-format=absolute --git-dir) || exit 1
common_dir=$(git rev-parse --path-format=absolute --git-common-dir) || exit 1
if [[ $git_dir == "$common_dir" ]]; then
  exit 0
fi

if [[ ! -e $shim ]]; then
  problem="$shim is missing in this worktree"
elif [[ $shim -ot $config ]]; then
  problem="$shim is older than $config"
else
  exit 0
fi

printf 'bazel_env: %s.\nRun this worktree'\''s own `bazelisk run %s`, then commit again.\n' \
  "$problem" "$label" >&2
exit 1
