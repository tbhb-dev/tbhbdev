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
elif [[ ! $shim -ot $config ]]; then
  exit 0
else
  problem="$shim is older than $config"
fi

# .bazel_env points into Bazel's output tree. Keep the stamp in this
# worktree's Git directory so the remedy only reads the generated shim.
stamp=$git_dir/worktree-env-ok
checksum_command=(sha256sum)
if ! command -v sha256sum >/dev/null; then
  checksum_command=(shasum -a 256)
fi
if [[ -e $shim && -r $stamp ]] && checksum=$("${checksum_command[@]}" <"$config") &&
  [[ $(<"$stamp") == "$checksum" ]]; then
  exit 0
fi

printf 'bazel_env: %s.\nRun this command from the worktree, then commit again:\n' "$problem" >&2
printf "bazelisk run %q -- update-symlink && test -e %q && %s < %q > \"\$(git rev-parse --git-path worktree-env-ok)\"\n" \
  "$label" "$shim" "${checksum_command[*]}" "$config" >&2
exit 1
