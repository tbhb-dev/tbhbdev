#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

manifest="factory/sibling-tags.manifest"
consumers="factory/config factory/cli"
base="main"

while (($# > 0)); do
  case $1 in
  --manifest)
    manifest=${2:?missing --manifest path}
    shift 2
    ;;
  --consumers)
    consumers=${2:?missing --consumers list}
    shift 2
    ;;
  --base)
    base=${2:?missing --base branch}
    shift 2
    ;;
  *)
    printf 'Unknown argument: %s\n' "$1" >&2
    exit 1
    ;;
  esac
done

declare -A want_ver
while read -r mod ver _ _; do
  [[ -z $mod || $mod == \#* || $ver == none ]] && continue
  want_ver["$mod"]=$ver
done <"$manifest"

if ((${#want_ver[@]} == 0)); then
  echo 'No sibling module tags in manifest.'
  exit 0
fi

root=$(pwd -P)
base_sha=$(git rev-parse --verify "refs/remotes/origin/$base")

for consumer in $consumers; do
  gomod="$root/$consumer/go.mod"
  [[ -f $gomod ]] || continue

  stale=()
  requires=$(awk '/^require \(/,/^\)/ { if (!/^require/ && !/^\)/) print } /^require [^ (]/ { sub(/^require /, ""); print }' "$gomod")
  while IFS= read -r line; do
    line=${line%%//*}
    read -r mod ver _ <<<"$line" || continue
    if [[ -n ${want_ver[$mod]:-} && $ver != "${want_ver[$mod]}" ]]; then
      stale+=("$mod@${want_ver[$mod]}")
    fi
  done <<<"$requires"

  if ((${#stale[@]} == 0)); then
    continue
  fi

  branch="chore/bump-sibling-pins-${consumer//\//-}"
  git checkout -q -B "$branch" "$base_sha"

  (
    cd "$root/$consumer"
    export GOWORK=off
    for req in "${stale[@]}"; do
      go get "$req"
    done
    go mod tidy
  )

  changed=$(git status --porcelain -- "$consumer")
  if [[ -z $changed ]]; then
    continue
  fi

  git add "$consumer/go.mod" "$consumer/go.sum"
  git commit -qm "chore(go): bump sibling pins for $consumer"
  git fetch -q origin "refs/heads/$branch:refs/remotes/origin/$branch" 2>/dev/null || true
  git push --force-with-lease -q origin "HEAD:refs/heads/$branch"

  pr_num=$(gh pr list --head "$branch" --state open --json number --jq '.[0].number // empty')
  if [[ -n $pr_num ]]; then
    echo "Refreshed existing pin-bump PR #$pr_num for $consumer."
  else
    gh pr create \
      --base "$base" \
      --head "$branch" \
      --title "chore(go): bump sibling pins for $consumer" \
      --body "$(printf '## Why\n\nSibling module tags advanced.\n\n## Behavior change\n\nBump %s sibling pins to %s.\n\n## Verification\n\nAutomated pin-bump update.\n' "$consumer" "${stale[*]}")"
  fi
done

git checkout -q --detach "$base_sha"
