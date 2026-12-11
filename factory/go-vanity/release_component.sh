#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Tag the next version of one component, a path in this repository, from the
# merges to main since its last tag that touched it. The change kinds in the
# commit subjects set the bump: a breaking change bumps the major (the minor
# while the major is 0), feat the minor, anything else the patch. The tag is
# annotated and carries the notes: one line per merged pull request. It names
# the newest component commit that leaves workflows unchanged. A rerun
# continues from the last published tag. The push is never forced, so a tag
# that exists is never replaced.
set -euo pipefail

component=${1:?missing component path}
head=$(git rev-parse HEAD)
main=$(git rev-parse --verify refs/remotes/origin/main)
if [[ $head != "$main" ]]; then
  echo 'Release tags require a checkout of origin/main.' >&2
  exit 1
fi

git fetch --no-tags origin "refs/tags/$component/v*:refs/tags/$component/v*"
latest=$(git for-each-ref --count=1 --sort=-version:refname --format='%(refname:short)' "refs/tags/$component/v*")
major=0 minor=0 patch=0 range=$head
if [[ -n $latest ]]; then
  re="^${component}/v(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\$"
  kind=$(git cat-file -t "refs/tags/$latest")
  if [[ ! $latest =~ $re || $kind != tag ]]; then
    echo "Unexpected release tag $latest." >&2
    exit 1
  fi
  major=${BASH_REMATCH[1]} minor=${BASH_REMATCH[2]} patch=${BASH_REMATCH[3]}
  last=$(git rev-parse --verify "$latest^{commit}")
  history=$(git rev-list --first-parent "$head")
  if ! grep -Fxq "$last" <<<"$history"; then
    echo "The last tag $latest is not on the history of main." >&2
    exit 1
  fi
  range="$last..$head"
fi

commits=$(git rev-list --first-parent --reverse "$range" -- "$component" \
  ":(exclude,glob)$component/**/*.md" ":(exclude,glob)$component/**/*_test.*")
if [[ -z $commits ]]; then
  echo "No releasable changes for $component."
  exit 0
fi

bump=1
notes=
target=
while IFS= read -r commit; do
  workflows=$(git diff-tree -r --root --no-commit-id --name-only --diff-merges=first-parent \
    "$commit" -- .github/workflows/)
  if [[ -z $workflows ]]; then
    target=$commit
  fi
  subject=$(git log -1 --format=%s "$commit")
  notes+="- $subject"$'\n'
  kind=1
  if [[ $subject =~ ^[a-z]+(\([^\)]*\))?(!)?: ]]; then
    [[ ${BASH_REMATCH[2]} == '!' ]] && kind=3
    [[ $subject == feat* && $kind -lt 2 ]] && kind=2
  fi
  body=$(git log -1 --format=%b "$commit")
  if grep -Eq '^BREAKING[ -]CHANGE:' <<<"$body"; then
    kind=3
  fi
  ((kind > bump)) && bump=$kind
done <<<"$commits"

if [[ -z $target ]]; then
  echo "Skipping $component: every releasable commit changes .github/workflows/."
  exit 0
fi

if [[ -z $latest ]]; then
  major=0 minor=1 patch=0
elif ((bump == 3 && major > 0)); then
  major=$((major + 1)) minor=0 patch=0
elif ((bump >= 2)); then
  minor=$((minor + 1)) patch=0
else
  patch=$((patch + 1))
fi
tag="$component/v$major.$minor.$patch"

git -c user.name='GitHub Actions' -c user.email=actions@github.com \
  tag -a "$tag" -m "${component##*/} ${tag##*/}"$'\n\n'"$notes" "$target"
if ! git push origin "refs/tags/$tag:refs/tags/$tag"; then
  git tag --delete "$tag"
  exit 1
fi
echo "Released $tag."
