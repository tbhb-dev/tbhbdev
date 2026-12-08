#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Tag a reviewed main commit and stage its release assets on a GitHub Release.
# Usage: release_cli.sh VERSION COMMIT ASSET_DIR draft|publish
# A retry for the same commit reuses the tag and the draft. A published release
# is immutable, so a repeat of it only checks that it matches.
set -euo pipefail

version=${1:?version} commit=${2:?commit} assets=${3:?asset directory} mode=${4:?draft or publish}
tag="factory/cli/v$version"
pin=factory/cli/src/tbhbdev/install/go_asset.py

fail() {
  echo "$*" >&2
  exit 1
}

[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Bad version $version."
[[ $commit =~ ^[0-9a-f]{40}$ ]] || fail 'The release needs a full commit.'
[[ $mode == draft || $mode == publish ]] || fail 'The mode is draft or publish.'
git merge-base --is-ancestor "$commit" refs/remotes/origin/main ||
  fail "Commit $commit is not on reviewed main."
passed=$(gh api "repos/$GITHUB_REPOSITORY/commits/$commit/check-runs" --jq \
  '[.check_runs[] | select(.name == "conclusion" and .conclusion == "success")] | length')
[[ $passed -gt 0 ]] || fail "The checks of $commit did not pass."

# The Python pin must name the release, or the installer would fetch another.
pinned=$(git show "$commit:$pin" | sed -n 's/^GO_RELEASE = "\(.*\)"$/\1/p')
[[ $pinned == "$version" ]] || fail "Stale pin: $pin names ${pinned:-nothing}, not $version."

names=$(cd "$assets" && printf '%s\n' * | sort)
count=$(wc -l <<<"$names")
[[ $count -eq 5 && $names == *SHA256SUMS* ]] ||
  fail 'Expected four assets and SHA256SUMS.'

git fetch --no-tags origin "refs/tags/$tag:refs/tags/$tag" 2>/dev/null || true
if existing=$(git rev-parse --verify --quiet "refs/tags/$tag^{commit}"); then
  [[ $existing == "$commit" ]] || fail "Tag $tag is at $existing, not $commit."
else
  git -c user.name='GitHub Actions' -c user.email=actions@github.com \
    tag -a "$tag" -m "command-line tool $version" "$commit"
  git push origin "refs/tags/$tag:refs/tags/$tag"
fi

if ! state=$(gh release view "$tag" --json isDraft --jq .isDraft 2>/dev/null); then
  gh release create "$tag" --draft --verify-tag --title "tbhbdev $version" --notes ''
  state=true
fi
if [[ $state == true ]]; then
  gh release upload "$tag" "$assets"/* --clobber
fi
staged=$(gh release view "$tag" --json assets --jq '.assets[].name')
staged=$(sort <<<"$staged")
[[ $staged == "$names" ]] ||
  fail "The release of $tag does not have the expected assets."
if [[ $state == true && $mode == publish ]]; then
  gh release edit "$tag" --draft=false
fi
