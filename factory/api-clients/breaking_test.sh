#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

git=$1
oasdiff=$2
contract=$3
contract_path=$(realpath "$contract")
contract_dir=${contract_path%/*}
base=$("$git" -C "$contract_dir" merge-base -- origin/main HEAD)
"$git" -C "$contract_dir" show "$base:./${contract_path##*/}" >"$TEST_TMPDIR/base.yaml"
"$oasdiff" breaking --fail-on WARN "$TEST_TMPDIR/base.yaml" "$contract"
