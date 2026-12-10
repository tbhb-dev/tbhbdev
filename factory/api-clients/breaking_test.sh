#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

checker=$PWD/$1
contract=$PWD/$2
oasdiff=$PWD/$3
cd "$TEST_TMPDIR"
git init -q
git config user.email api-test@example.com
git config user.name 'API contract test'
mkdir -p factory/api/openapi
cp "$contract" factory/api/openapi/api.yaml
git add factory/api/openapi/api.yaml
git commit -qm 'Add contract'
base=$(git rev-parse HEAD)
BUILD_WORKSPACE_DIRECTORY=$PWD "$checker" "$oasdiff" "$base" HEAD

# Remove the response field and its required marker, leaving a valid schema.
sed '/required: \[version\]/,$d' "$contract" >factory/api/openapi/api.yaml
git commit -qam 'Remove response field'
status=0
output=$(BUILD_WORKSPACE_DIRECTORY=$PWD "$checker" "$oasdiff" "$base" HEAD 2>&1) || status=$?
printf '%s\n' "$output"
[[ $status == 1 && $output == *response-required-property-removed* ]]
