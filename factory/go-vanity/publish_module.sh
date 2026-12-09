#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

case ${1:-} in
config | support | x) module="factory/$1" ;;
*)
  echo 'Expected the config, support or x module.' >&2
  exit 1
  ;;
esac
first=${2:-}
head=$(git rev-parse HEAD)
main=$(git rev-parse --verify refs/remotes/origin/main)
if [[ $head != "$main" ]]; then
  echo 'Module tags require a checkout of origin/main.' >&2
  exit 1
fi
history=$(git rev-list --first-parent "$head")
if [[ ! $first =~ ^[0-9a-f]{40}$ ]] || ! grep -Fxq "$first" <<<"$history"; then
  echo "The first release of $module must be a full commit on main." >&2
  exit 1
fi
git cat-file -e "$first:$module/go.mod"

git fetch --no-tags origin "refs/tags/$module/v*:refs/tags/$module/v*"
latest=$(git for-each-ref --count=1 --sort=-version:refname --format='%(refname)' "refs/tags/$module/v*")
last=$first
patch=0
if [[ -n $latest ]]; then
  if [[ ! $latest =~ ^refs/tags/$module/v0\.1\.(0|[1-9][0-9]*)$ ]]; then
    echo "Unexpected module tag $latest." >&2
    exit 1
  fi
  patch=$((BASH_REMATCH[1] + 1))
  last=$(git rev-parse --verify "$latest^{commit}")
  original=$(git rev-parse --verify "refs/tags/$module/v0.1.0^{commit}")
  if [[ $original != "$first" ]] || ! grep -Fxq "$last" <<<"$history" ||
    ! git merge-base --is-ancestor "$first" "$last"; then
    echo "Existing tags for $module do not match its release history on main." >&2
    exit 1
  fi
fi

commits=$(git log --first-parent --reverse --format=%H "$last..$head" -- \
  "$module/go.mod" "$module/go.sum" ":(glob)$module/**/*.go" \
  ':(exclude,glob)**/*_test.go' ':(exclude,glob)**/doc.go')
if [[ -z $latest ]]; then
  commits="$first${commits:+$'\n'$commits}"
fi
if [[ -z $commits ]]; then
  echo "No publishable changes for $module."
  exit 0
fi

while IFS= read -r commit; do
  tag="$module/v0.1.$patch"
  git -c user.name='GitHub Actions' -c user.email=actions@github.com \
    tag -a "$tag" -m "${module#factory/} ${tag##*/}" "$commit"
  if ! git push origin "refs/tags/$tag:refs/tags/$tag"; then
    git tag --delete "$tag"
    exit 1
  fi
  patch=$((patch + 1))
done <<<"$commits"
