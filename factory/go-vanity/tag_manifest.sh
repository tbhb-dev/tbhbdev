#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

out="factory/sibling-tags.manifest"
commit="HEAD"
fetch=1

while (($# > 0)); do
  case $1 in
  --out)
    out=${2:?missing --out path}
    shift 2
    ;;
  --commit)
    commit=${2:?missing --commit ref}
    shift 2
    ;;
  --no-fetch)
    fetch=0
    shift
    ;;
  *)
    printf 'Unknown argument: %s\n' "$1" >&2
    exit 1
    ;;
  esac
done

shallow=$(git rev-parse --is-shallow-repository)
if [[ $shallow == true ]]; then
  echo 'Incomplete history: shallow repository cannot select sibling tags.' >&2
  exit 1
fi

target=$(git rev-parse --verify "${commit}^{commit}")

if ((fetch == 1)) && git remote get-url origin >/dev/null 2>&1; then
  git fetch --no-tags origin \
    'refs/tags/factory/config/v*:refs/tags/factory/config/v*' \
    'refs/tags/factory/x/v*:refs/tags/factory/x/v*'
fi

mkdir -p "$(dirname "$out")"
tmp=$(mktemp "${out}.XXXXXX")
trap 'rm -f "$tmp"' EXIT

for mod in config x; do
  prefix="factory/$mod"
  import_path="go.tbhb.dev/tbhbdev/$prefix"
  best_maj=-1
  best_min=-1
  best_pat=-1
  best_peeled=""

  refs=$(git for-each-ref --format='%(refname) %(objecttype) %(*objectname)' "refs/tags/$prefix/v*")
  while IFS=' ' read -r ref objtype peeled; do
    [[ $objtype == tag && -n $peeled ]] || continue
    if [[ ! $ref =~ ^refs/tags/$prefix/v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
      continue
    fi
    maj=${BASH_REMATCH[1]}
    min=${BASH_REMATCH[2]}
    pat=${BASH_REMATCH[3]}
    if ! git merge-base --is-ancestor "$peeled" "$target"; then
      continue
    fi
    if ((maj > best_maj || (maj == best_maj && (min > best_min || (min == best_min && pat > best_pat))))); then
      best_maj=$maj
      best_min=$min
      best_pat=$pat
      best_peeled=$peeled
    fi
  done <<<"$refs"

  if [[ -n $best_peeled ]]; then
    if git diff --quiet "$best_peeled" "$target" -- \
      "$prefix/go.mod" "$prefix/go.sum" ":(glob)$prefix/**/*.go" \
      ':(exclude,glob)**/*_test.go' ':(exclude,glob)**/doc.go'; then
      state=clean
    else
      state=dirty
    fi
    printf '%s v%d.%d.%d %s %s\n' "$import_path" "$best_maj" "$best_min" "$best_pat" "$best_peeled" "$state" >>"$tmp"
  else
    printf '%s none - dirty\n' "$import_path" >>"$tmp"
  fi
done

mv "$tmp" "$out"
