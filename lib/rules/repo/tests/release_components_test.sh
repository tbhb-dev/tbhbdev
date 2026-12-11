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

# A contents-only release uses the current main tip. Fetch it after minting
# the App token so that step cannot make the checkout stale before tagging.
if ! awk '
  /^  release:$/ { in_release = 1; next }
  in_release && /^  [a-z]+:$/ { exit }
  in_release && /^      - name:/ {
    checkout = ($0 == "      - name: Checkout main with release history")
  }
  in_release && /^          permission-contents: write$/ { contents = 1 }
  in_release && contents && checkout && /^          ref: refs\/heads\/main$/ { main = 1 }
  in_release && main && /bash factory\/go-vanity\/release_component.sh / { release = 1 }
  END { exit !release }
' "$workflow"; then
  echo 'FAIL: The release job must check out the live main branch after minting the contents-only App token' >&2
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

# A pull request that changes the release flow rehearses it before merge.
if ! awk '
  /^  pull_request:$/ { in_pr = 1; next }
  in_pr && /^  [a-z_]+:$/ { in_pr = 0 }
  in_pr && $0 == "      - factory/go-vanity/release_component.sh" { script = 1 }
  in_pr && $0 == "      - .github/workflows/release-components.yml" { flow = 1 }
  in_pr && $0 == "      - factory/*/container/**" { images = 1 }
  $0 ~ /run: bash lib\/rules\/repo\/tests\/release_flow_check.sh$/ { job = 1 }
  END { exit !(script && flow && images && job) }
' "$workflow"; then
  echo 'FAIL: pull requests that change the release flow must run release_flow_check.sh' >&2
  exit 1
fi
