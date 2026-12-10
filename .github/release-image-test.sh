#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Checks that the events asset records the image digest and Compose hash.

set -euo pipefail

script="$PWD/.github/release-image.sh"
work="$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/release-image.XXXXXX")"
trap 'rm -rf "$work"' EXIT
cd "$work"
repository=ghcr.io/tbhb-dev/tbhbdev-events
compose=ops/apps/events/compose.yaml
zeros="$(printf 'a%.0s' {1..64})"
digest="sha256:$zeros"
other="sha256:${zeros//a/b}"
mkdir -p layout "$(dirname "$compose")"
printf '{"manifests":[{"digest":"%s"}]}' "$digest" >layout/index.json
printf 'name: events\n' >"$compose"
compose_sum="$(sha256sum "$compose")"
expected_hash="sha256:${compose_sum%% *}"

bash "$script" layout "$repository" "$digest" "$digest" release-image.json "$compose"
jq -e --arg digest "$digest" --arg image "$repository@$digest" \
  --arg file "$compose" --arg hash "$expected_hash" \
  '. == {image: $image, digest: $digest, compose: {($file): $hash}}' release-image.json
rm release-image.json

for pair in "$other $digest" "$digest $other"; do
  if bash "$script" layout "$repository" "${pair% *}" "${pair#* }" release-image.json "$compose"; then
    echo "Accepted mismatched digests: $pair" >&2
    exit 1
  fi
  test ! -e release-image.json
done

bad=sha256:bad
printf '{"manifests":[{"digest":"%s"}]}' "$bad" >layout/index.json
if bash "$script" layout "$repository" "$bad" "$bad" release-image.json "$compose"; then
  echo 'Accepted a malformed digest' >&2
  exit 1
fi
test ! -e release-image.json
