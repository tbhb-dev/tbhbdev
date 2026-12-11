#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail
workflow=${TEST_SRCDIR:?}/${WORKFLOW_RLOCATIONPATH:?}

# The tag target can change both a component and a workflow file.
if ! awk '
  /^  release:$/ { in_job = 1; next }
  in_job && /^  [^ ]/ { exit }
  in_job && /^      - / { in_step = 0; in_inputs = 0 }
  in_job && /^        id: release-token$/ { in_step = 1 }
  in_step && /^        [^ ]/ { in_inputs = ($0 == "        with:") }
  in_inputs && /^          permission-workflows: write([[:blank:]]+#.*)?[[:blank:]]*$/ { found = 1 }
  END { exit !found }
' "$workflow"; then
  echo 'FAIL: the release App token must request Workflows write permission' >&2
  exit 1
fi

# Bazel reports output paths relative to its execution root in cquery.
# The workflow reads the index from the checkout, outside that root.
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
