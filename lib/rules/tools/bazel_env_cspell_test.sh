#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# `pr check` runs cspell from the shared bazel_env shim directory, so the
# bazel_env tools dictionary must name it and point at the pinned binary.
set -euo pipefail

build_file="$TEST_SRCDIR/$BUILD_RLOCATIONPATH"
if ! grep -qE '^        "cspell": "//lint/private/cspell",$' "$build_file"; then
  echo "bazel_env has no cspell shim pointing at //lint/private/cspell" >&2
  exit 1
fi
echo "PASS: bazel_env shims cspell"
