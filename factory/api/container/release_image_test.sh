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

# The image job builds and uploads from the tag the release job hands on, not
# from the triggering commit. Resolve the workflow's own expressions with an
# API tag that an unrelated push has since passed.
workflow="$TEST_SRCDIR/$WORKFLOW_RLOCATIONPATH"
# shellcheck disable=SC2016
handoff='${{ needs.release.outputs.api_tag }}'
image_job="$(sed -n '/^  image:/,$p' "$workflow")"
grep -Fxq "      api_tag: \${{ steps.publish.outputs.api_tag }}" "$workflow"
grep -Fq "needs.release.outputs.api_tag != ''" <<<"$image_job"
if grep -Fq 'github.sha' <<<"$image_job" || grep -Fq 'GITHUB_SHA' <<<"$image_job"; then
  echo 'The image job reads the triggering commit.' >&2
  exit 1
fi
ref="$(grep -E '^ +ref: ' <<<"$image_job")"
ref="${ref##*ref: }"
upload_step="$(sed -n '/Upload release-image.json/,/Pull the image/p' <<<"$image_job")"
upload_tag="$(grep -E '^ +TAG: ' <<<"$upload_step")"
upload_tag="${upload_tag##*TAG: }"
test "$ref" = "refs/tags/$handoff"
test "$upload_tag" = "$handoff"
api_tag="factory/api/v0.1.0"
ref="${ref//"$handoff"/$api_tag}"

export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export GIT_AUTHOR_NAME=T GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=T GIT_COMMITTER_EMAIL=t@example.com
repo="$work/repo"
git init -q "$repo"
mkdir -p "$repo/ops/apps/api"
printf 'image: api:1\n' >"$repo/ops/apps/api/compose.yaml"
git -C "$repo" add -A
git -C "$repo" commit -qm 'fix(api): release'
git -C "$repo" tag -a "$api_tag" -m release
printf 'image: api:2\n' >"$repo/ops/apps/api/compose.yaml"
git -C "$repo" commit -qam 'chore: unrelated push'
git -C "$repo" checkout -q --detach "$ref"
tagged_sum="$(sha256sum "$repo/ops/apps/api/compose.yaml")"
printf 'image: api:1\n' >"$work/v1.yaml"
v1_sum="$(sha256sum "$work/v1.yaml")"
test "${tagged_sum%% *}" = "${v1_sum%% *}"
bash "$script" "$work/layout" ghcr.io/example/api "$digest" "$digest" "$work/tagged.json" "$repo/ops/apps/api/compose.yaml"
tagged_hash="$(jq -r '.compose | to_entries[0].value' "$work/tagged.json")"
test "$tagged_hash" = "sha256:${tagged_sum%% *}"
