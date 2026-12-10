#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Publish the GitHub release for a component's newest tag and name the tag that
# still needs its release asset. Prints the tag on stdout when the release was
# just created or repaired, or when it lacks the named asset; prints nothing
# when the release is complete or the component has no tag. A rerun therefore
# hands the same tag on until the asset is uploaded, and an unrelated push after
# publication hands nothing on.
#
# Usage: release_publish.sh COMPONENT [ASSET]
set -euo pipefail

component=${1:?missing component path}
asset=${2:-}

tag=$(git for-each-ref --count=1 --sort=-version:refname \
  --format='%(refname:short)' "refs/tags/$component/v*")
[[ -n $tag ]] || exit 0

if ! gh release view "$tag" >/dev/null 2>&1; then
  notes=$(git tag -l --format='%(contents)' "$tag")
  gh release create "$tag" --verify-tag --title "$tag" --notes "$notes" >&2
fi
[[ -n $asset ]] || exit 0

names=$(gh release view "$tag" --json assets --jq '.assets[].name')
if ! grep -Fxq -- "$asset" <<<"$names"; then
  echo "$tag"
fi
