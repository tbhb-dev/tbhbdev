#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Usage: publish_cli_release.sh VERSION COMMIT ASSET_DIR draft|publish
#
# Tags the reviewed main commit factory/cli/vVERSION, stages the release
# assets on a draft GitHub Release, and for `publish` makes it public. A retry
# for the same commit reuses the tag and the draft.

set -euo pipefail

version=${1:-} commit=${2:-} dir=${3:-} mode=${4:-}
here=$(dirname "$0")
tag="factory/cli/v$version"
expected=$(printf '%s\n' SHA256SUMS tbhbdev-next_{darwin,linux}_{amd64,arm64} | sort)

fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

[[ $version =~ ^(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}$ && $commit =~ ^[0-9a-f]{40}$ &&
  $mode =~ ^(draft|publish)$ ]] || fail 'Expected VERSION, a full COMMIT, ASSET_DIR and draft or publish.'
head=$(git rev-parse HEAD)
[[ $head == "$commit" ]] || fail "$commit is not the checked-out commit."
git rev-list --first-parent refs/remotes/origin/main | grep -Fxq "$commit" ||
  fail "$commit is not on reviewed main."

# Every sibling module the command-line module requires must be pinned to the
# newest tag reachable from the commit, with no later source change.
manifest=$(mktemp)
trap 'rm -f "$manifest"' EXIT
bash "$here/tag_manifest.sh" --out "$manifest" --commit "$commit"
while read -r module pinned; do
  awk -v m="$module" -v v="$pinned" '$1 == m && $2 == v && $4 == "clean" { ok = 1 } END { exit !ok }' "$manifest" ||
    fail "stale pin: $module $pinned"
done < <(git show "$commit:factory/cli/go.mod" |
  grep -oE 'go\.tbhb\.dev/tbhbdev/factory/(config|x) v[0-9.]+' || true)

present=$(find "$dir" -type f -printf '%f\n' | sort)
[[ $present == "$expected" ]] || fail "The assets in $dir are incomplete."

git fetch --no-tags origin "refs/tags/$tag:refs/tags/$tag" 2>/dev/null || true
if git rev-parse --verify -q "refs/tags/$tag" >/dev/null; then
  peeled=$(git rev-parse "refs/tags/$tag^{commit}")
  [[ $peeled == "$commit" ]] ||
    fail "tag $tag is at another commit."
else
  git -c user.name='GitHub Actions' -c user.email=actions@github.com \
    tag -a "$tag" -m "cli v$version" "$commit"
  git push origin "refs/tags/$tag:refs/tags/$tag" || {
    git tag --delete "$tag"; exit 1
  }
fi

draft=$(gh release view "$tag" --json isDraft --jq .isDraft 2>/dev/null) || {
  gh release create "$tag" --draft --verify-tag --title "tbhbdev-next $version" --notes "Release of $commit."
  draft=true
}
if [[ $draft == true ]]; then
  gh release upload "$tag" --clobber "$dir"/*
  assets=$(gh release view "$tag" --json assets --jq '.assets[].name' | sort)
  [[ $assets == "$expected" ]] || fail "The draft for $tag is incomplete."
  if [[ $mode == publish ]]; then
    gh release edit "$tag" --draft=false
  fi
fi
