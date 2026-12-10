#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Writes release-image.json for the promoter: the image reference by digest and
# the SHA-256 of the Compose file. Refuses to write when the digest in the
# built layout, the digest the registry holds after the push and the digest the
# attestation names are not one digest.
#
# Usage: release-image.sh LAYOUT REPOSITORY PUSHED ATTESTED OUT COMPOSE

set -euo pipefail

layout="$1"
repository="$2"
pushed="$3"
attested="$4"
out="$5"
compose="$6"

built="$(jq -r '.manifests[0].digest' "$layout/index.json")"
if [[ ! $built =~ ^sha256:[0-9a-f]{64}$ || $built != "$pushed" || $built != "$attested" ]]; then
  printf 'Invalid or mismatched digests: built %s, pushed %s, attested %s\n' "$built" "$pushed" "$attested" >&2
  exit 1
fi

sum="$(sha256sum "$compose")"

jq -n --arg image "$repository@$built" --arg digest "$built" --arg file "$compose" --arg hash "sha256:${sum%% *}" \
  '{image: $image, digest: $digest, compose: {($file): $hash}}' >"$out"
