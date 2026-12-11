#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Bazel reports output paths relative to its execution root in cquery.
# The workflow reads the index from the checkout, outside that root.
set -euo pipefail
workflow=${TEST_SRCDIR:?}/${WORKFLOW_RLOCATIONPATH:?}

if grep -q 'permission-workflows:' "$workflow"; then
  echo 'FAIL: the release App token must never request workflows permission' >&2
  exit 1
fi

layout=$(awk '
  $0 == "      - name: Push the image by digest" { in_step = 1; next }
  in_step && /^      - name:/ { exit }
  in_step && /^          layout=/ { print }
' "$workflow")
# shellcheck disable=SC2016 # Match the literal workflow source.
expected='          layout="$(bazelisk info --config=ci bazel-bin)/${COMPONENT}/container/image_multiarch"'
if [[ $layout != "$expected" ]]; then
  echo 'FAIL: "Push the image by digest" must resolve the layout under the absolute Bazel bin path' >&2
  exit 1
fi
