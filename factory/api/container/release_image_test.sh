#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Checks that the asset carries the digest only when the built, pushed and
# attested digests are equal.

set -euo pipefail

script="factory/api/container/release_image.sh"
work="$(mktemp -d)"
zeros="$(printf 'a%.0s' {1..64})"
digest="sha256:$zeros"
other="sha256:${zeros//a/b}"
mkdir "$work/layout"
printf '{"manifests":[{"digest":"%s"}]}' "$digest" >"$work/layout/index.json"
printf 'name: api\n' >"$work/compose.yaml"
compose_sum="$(sha256sum "$work/compose.yaml")"
expected_hash="sha256:${compose_sum%% *}"

bash "$script" "$work/layout" ghcr.io/example/api "$digest" "$digest" "$work/out.json" "$work/compose.yaml"
got_digest="$(jq -r .digest "$work/out.json")"
got_image="$(jq -r .image "$work/out.json")"
got_hash="$(jq -r --arg file "$work/compose.yaml" '.compose[$file]' "$work/out.json")"
test "$got_digest" = "$digest"
test "$got_image" = "ghcr.io/example/api@$digest"
test "$got_hash" = "$expected_hash"

for case in "$other $digest" "$digest $other"; do
  rm -f "$work/out.json"
  # shellcheck disable=SC2086
  if bash "$script" "$work/layout" ghcr.io/example/api $case "$work/out.json" "$work/compose.yaml" 2>/dev/null; then
    echo "Accepted mismatched digests: $case" >&2
    exit 1
  fi
  test ! -e "$work/out.json"
done
