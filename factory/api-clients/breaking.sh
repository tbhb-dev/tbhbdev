#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

oasdiff=$1
git=(git -C "${BUILD_WORKSPACE_DIRECTORY:?}")
head=$3
base=$("${git[@]}" merge-base -- "$2" "$head")
contract=factory/api/openapi/api.yaml
if ! "${git[@]}" cat-file -e "$base:$contract" 2>/dev/null; then
  exit 0
fi

scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
"${git[@]}" show "$base:$contract" >"$scratch/base.yaml"
"${git[@]}" show "$head:$contract" >"$scratch/head.yaml"
"$oasdiff" breaking --fail-on ERR "$scratch/base.yaml" "$scratch/head.yaml"
