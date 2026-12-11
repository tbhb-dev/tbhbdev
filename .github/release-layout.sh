#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Resolves the built image index of one component and prints `layout=` and
# `digest=` lines for $GITHUB_OUTPUT. The layout lies under Bazel's absolute
# bin path: Bazel reports output paths relative to its execution root, and the
# workflow reads the index from the checkout, outside that root. The release
# push and the pull request rehearsal both run this script.
#
# Usage: release-layout.sh COMPONENT

set -euo pipefail

component="$1"
bin="$(bazelisk info --config=ci bazel-bin)"
if [[ $bin != /* ]]; then
  echo "::error::Bazel bin path is not absolute: $bin" >&2
  exit 1
fi
layout="$bin/$component/container/image_multiarch"
if [[ ! -f "$layout/index.json" ]]; then
  echo "::error::Image layout is missing $layout/index.json" >&2
  exit 1
fi
digest="$(jq -r '.manifests[0].digest' "$layout/index.json")"
if [[ ! $digest =~ ^sha256:[0-9a-f]{64}$ ]]; then
  echo "::error::Image index holds no valid digest: $digest" >&2
  exit 1
fi
printf 'layout=%s\ndigest=%s\n' "$layout" "$digest"
