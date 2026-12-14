#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Checks the image index download and the release asset's digest and Compose hash.

set -euo pipefail

workflow=.github/workflows/release-components.yml
if ! awk '
  /^  image:$/ { image_job = 1 }
  image_job && /service: \[.*[ ,\[]dispatcher[ ,\]]/ { in_matrix = 1 }
  /for component in .* factory\/dispatcher[ ;]/ { tags_dispatcher = 1 }
  END { exit !(in_matrix && tags_dispatcher) }
' "$workflow"; then
  echo 'Dispatcher must be in the image matrix and the default release components' >&2
  exit 1
fi

if ! awk '
  /^[[:space:]]+- name:/ { build_index = ($0 ~ /- name: Build the image index$/) }
  build_index && /bazelisk build / && /[[:space:]]--remote_download_toplevel([[:space:]]|$)/ { found = 1 }
  END { exit !found }
' "$workflow"; then
  echo 'Build the image index must pass --remote_download_toplevel' >&2
  exit 1
fi

for platform in iOS macOS; do
  if ! awk -v platform="$platform" '
    /^      - name: Push the image by digest$/ { push = NR }
    $0 == "      - name: Check the " platform " backend version" { check = NR }
    NR == check + 1 && /steps.release.outputs.tag/ && /matrix.service ==/ &&
      $0 ~ ("bff-" tolower(platform)) { guarded = 1 }
    /^      - name: Upload release-image.json$/ { upload = NR }
    END { exit !(guarded && push && push < check && check < upload) }
  ' "$workflow"; then
    echo "$platform releases must check the backend version after pushing the digest and before uploading release-image.json" >&2
    exit 1
  fi
done

upload=$(awk '
  $0 == "      - name: Upload release-image.json" { in_step = 1; next }
  in_step && /^      - name:/ { exit }
  in_step && /^        run: \|$/ { in_run = 1; next }
  in_run { print }
' "$workflow")
script="$PWD/.github/release-image.sh"
work="$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/release-image.XXXXXX")"
trap 'rm -rf "$work"' EXIT
repository=ghcr.io/tbhb-dev/tbhbdev-dispatcher
compose=ops/apps/dispatcher/compose.yaml
zeros="$(printf 'a%.0s' {1..64})"
digest="sha256:$zeros"
other="sha256:${zeros//a/b}"
mkdir -p "$work/layout" "$work/$(dirname "$compose")"
cp "$compose" "$work/$compose"
cd "$work"
printf '{"manifests":[{"digest":"%s"}]}' "$digest" >layout/index.json
compose_sum="$(sha256sum "$compose")"
expected_hash="sha256:${compose_sum%% *}"

# The upload script calls these exported stubs in its Bash process.
# shellcheck disable=SC2329
(
  export COMPONENT=factory/dispatcher REPOSITORY=$repository COMPOSE=$compose
  export TAG=factory/dispatcher/v0.1.0 DIGEST=$digest LAYOUT=layout
  export GITHUB_SHA=trigger RUNNER_TEMP=$work
  docker() {
    [[ $* == "buildx imagetools inspect $repository@$digest --format {{.Manifest.Digest}}" ]] || return 1
    printf '%s\n' "$digest"
  }
  git() {
    [[ $* == "show trigger:.github/release-image.sh" ]] || return 1
    cat "$script"
  }
  gh() {
    case $* in
    "attestation verify oci://$repository@$digest --owner tbhb-dev --format json")
      jq -n --arg hash "$zeros" '[{verificationResult: {statement: {subject: [{digest: {sha256: $hash}}]}}}]'
      ;;
    "release upload factory/dispatcher/v0.1.0 $work/release-image.json --clobber")
      cp "$4" uploaded.json
      ;;
    *) return 1 ;;
    esac
  }
  export script repository digest zeros work
  export -f docker git gh
  bash -c "$upload"
)
jq -e --arg digest "$digest" --arg image "$repository@$digest" \
  --arg file "$compose" --arg hash "$expected_hash" \
  '. == {image: $image, digest: $digest, compose: {($file): $hash}}' uploaded.json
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
