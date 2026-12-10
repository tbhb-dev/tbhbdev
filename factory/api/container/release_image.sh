#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Writes release-image.json for the promoter: the image reference by digest and
# the SHA-256 of each Compose file. Refuses to write when the digest in the
# built layout, the digest the registry holds after the push and the digest the
# attestation names are not one digest.
#
# Usage: release_image.sh LAYOUT REPOSITORY PUSHED ATTESTED OUT COMPOSE...

set -euo pipefail

layout="$1"
repository="$2"
pushed="$3"
attested="$4"
out="$5"
shift 5

built="$(jq -r '.manifests[0].digest' "$layout/index.json")"
if [[ $built == "$pushed" && $built == "$attested" ]]; then
  :
else
  printf 'Digest mismatch: built %s, pushed %s, attested %s\n' "$built" "$pushed" "$attested" >&2
  exit 1
fi

hashes='{}'
for file in "$@"; do
  sum="$(sha256sum "$file")"
  hashes="$(jq -c --arg file "$file" --arg hash "sha256:${sum%% *}" '. + {($file): $hash}' <<<"$hashes")"
done

jq -n --arg image "$repository@$built" --arg digest "$built" --argjson compose "$hashes" \
  '{image: $image, digest: $digest, compose: $compose}' >"$out"
