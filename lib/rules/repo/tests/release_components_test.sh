#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# The release workflow's image jobs read the image layout from disk after the
# build. CI sets --remote_download_outputs=minimal, so the build step must ask
# for the top-level outputs or the layout stays in the remote cache.
#
# WORKFLOW_RLOCATIONPATH is the workflow's runfiles path.
set -euo pipefail
workflow=${TEST_SRCDIR:?}/${WORKFLOW_RLOCATIONPATH:?}

step_run() {
  awk -v step="      - name: $1" '
    $0 == step { in_step = 1; next }
    in_step && /^      - name:/ { exit }
    in_step && /^        run: / { print }' "$workflow"
}

build=$(step_run 'Build the image index')
[[ -n $build ]] || {
  echo 'FAIL: the workflow has no "Build the image index" step' >&2
  exit 1
}
[[ " $build " == *' --remote_download_toplevel '* ]] || {
  echo 'FAIL: "Build the image index" does not pass --remote_download_toplevel' >&2
  exit 1
}
echo 'PASS: the image index build downloads its top-level outputs'
