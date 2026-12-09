#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

out="factory/sibling-tags.manifest"
commit="HEAD"
while (($# > 0)); do
  case $1 in
  --out)
    out=${2:?missing --out path}; shift 2
    ;;
  --commit)
    commit=${2:?missing --commit ref}; shift 2
    ;;
  *)
    printf 'Unknown argument: %s\n' "$1" >&2; exit 1
    ;;
  esac
done

shallow=$(git rev-parse --is-shallow-repository)
[[ $shallow != true ]] || {
  echo 'Incomplete history: shallow repository.' >&2; exit 1
}
target=$(git rev-parse --verify "${commit}^{commit}")
if git remote get-url origin >/dev/null 2>&1; then
  git fetch --no-tags origin \
    'refs/tags/factory/config/v*:refs/tags/factory/config/v*' \
    'refs/tags/factory/support/v*:refs/tags/factory/support/v*' \
    'refs/tags/factory/x/v*:refs/tags/factory/x/v*'
fi

mkdir -p "$(dirname "$out")"
tmp=$(mktemp "${out}.XXXXXX")
trap 'rm -f "$tmp"' EXIT

for mod in config support x; do
  prefix="factory/$mod"
  best_maj=-1 best_min=-1 best_pat=-1 best_peeled=""
  refs=$(git for-each-ref --format='%(refname) %(objecttype) %(*objectname)' "refs/tags/$prefix/v*")
  while IFS=' ' read -r ref objtype peeled; do
    [[ $objtype == tag && -n $peeled ]] || continue
    [[ $ref =~ ^refs/tags/$prefix/v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || continue
    maj=${BASH_REMATCH[1]} min=${BASH_REMATCH[2]} pat=${BASH_REMATCH[3]}
    git merge-base --is-ancestor "$peeled" "$target" || continue
    if ((maj > best_maj || (maj == best_maj && (min > best_min || (min == best_min && pat > best_pat))))); then
      best_maj=$maj best_min=$min best_pat=$pat best_peeled=$peeled
    fi
  done <<<"$refs"

  if [[ -n $best_peeled ]]; then
    state=dirty
    if git diff --quiet "$best_peeled" "$target" -- \
      "$prefix/go.mod" "$prefix/go.sum" ":(glob)$prefix/**/*.go" ':(exclude,glob)**/*_test.go' ':(exclude,glob)**/doc.go'; then
      state=clean
    fi
    printf 'go.tbhb.dev/tbhbdev/%s v%d.%d.%d %s %s\n' "$prefix" "$best_maj" "$best_min" "$best_pat" "$best_peeled" "$state" >>"$tmp"
  else
    printf 'go.tbhb.dev/tbhbdev/%s none - dirty\n' "$prefix" >>"$tmp"
  fi
done
mv "$tmp" "$out"
