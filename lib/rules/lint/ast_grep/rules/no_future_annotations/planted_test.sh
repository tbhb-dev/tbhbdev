#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

lint="$TEST_SRCDIR/$LINT_RLOCATIONPATH"
git="$TEST_SRCDIR/$GIT_RLOCATIONPATH"
fixture_dir="$TEST_SRCDIR/${FIXTURE_RLOCATIONPATH%/factory/*}"
fixtures=lint/ast_grep/rules/no_future_annotations/testdata

repo="$TEST_TMPDIR/repo"
export BUILD_WORKSPACE_DIRECTORY="$repo"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
in_repo() { "$git" -C "$repo" "$@"; }

mkdir -p "$repo"
in_repo init -q -b main
in_repo config user.name 'Fixture Author'
in_repo config user.email fixture@example.com
in_repo commit -qm baseline --allow-empty
in_repo switch -qc topic
mkdir -p "$repo/$fixtures"
cp -R "$fixture_dir/factory" "$repo/$fixtures/"
in_repo add .
in_repo commit -qm topic

status=0
output=$("$lint" --changed main 2>&1) || status=$?
printf '%s\n' "$output"
[[ $status == 1 ]]
[[ $output == *"error[no-future-annotations]"* ]]
[[ $output == *planted_future.py:* ]]
