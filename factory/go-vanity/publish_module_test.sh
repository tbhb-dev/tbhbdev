#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

publisher="$TEST_SRCDIR/$PUBLISH_RLOCATIONPATH"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com

origin="$TEST_TMPDIR/origin"
git init -q --bare --initial-branch=main "$origin"
git clone -q "$origin" "$TEST_TMPDIR/work"
cd "$TEST_TMPDIR/work"

# Model the tag rulesets on the receiving side, where credentials matter.
mkdir -p "$origin/hooks"
cat >"$origin/hooks/pre-receive" <<'HOOK'
#!/usr/bin/env bash
set -euo pipefail
while read -r old _ ref; do
  case $ref in
    refs/tags/factory/config/v* | refs/tags/factory/support/v* | refs/tags/factory/x/v*)
      if [[ $old =~ [^0] || ${RELEASE_WRITER:-} != yes ]]; then
        printf 'Protected tag refused: %s\n' "$ref" >&2
        exit 1
      fi
      ;;
  esac
done
HOOK
chmod +x "$origin/hooks/pre-receive"

expect_tag() {
  local tag=$1 commit=$2 type peeled
  type=$(git -C "$origin" cat-file -t "refs/tags/$tag")
  peeled=$(git -C "$origin" rev-parse "refs/tags/$tag^{commit}")
  [[ $type == tag && $peeled == "$commit" ]]
}

for module in config support x; do
  mkdir -p "factory/$module/pkg"
  printf 'module example.com/factory/%s\n' "$module" >"factory/$module/go.mod"
  printf 'package pkg\n' >"factory/$module/pkg/source.go"
done
git add factory
git commit -qm 'Add the releasable modules'
first=$(git rev-parse HEAD)
git push -q origin main

if rejected=$(bash "$publisher" config "$first" 2>&1); then
  echo 'Publishing with an ordinary credential unexpectedly succeeded' >&2
  exit 1
fi
[[ $rejected == *'Protected tag refused: refs/tags/factory/config/v0.1.0'* ]] || {
  printf '%s\n' "$rejected" >&2
  exit 1
}
tags=$(git -C "$origin" tag --list)
[[ -z $tags ]]

export RELEASE_WRITER=yes
for module in config support x; do
  bash "$publisher" "$module" "$first"
  expect_tag "factory/$module/v0.1.0" "$first"
done

printf '# Configuration\n' >factory/config/README.md
printf '// Package x groups shared packages.\npackage x\n' >factory/x/doc.go
printf '// Package support groups helpers.\npackage support\n' >factory/support/doc.go
git add factory
git commit -qm 'Change documentation only'
git push -q origin main
for module in config support x; do
  bash "$publisher" "$module" "$first"
done
tags=$(git -C "$origin" tag --list)
[[ $tags == $'factory/config/v0.1.0\nfactory/support/v0.1.0\nfactory/x/v0.1.0' ]]

printf 'const Version = 1\n' >>factory/config/pkg/source.go
git commit -qam 'Advance config'
config_next=$(git rev-parse HEAD)
printf 'const Version = 1\n' >>factory/support/pkg/source.go
git commit -qam 'Advance support'
support_next=$(git rev-parse HEAD)
printf 'const Version = 1\n' >>factory/x/pkg/source.go
git commit -qam 'Advance x'
x_next=$(git rev-parse HEAD)
printf 'const Extra = 2\n' >>factory/config/pkg/source.go
git commit -qam 'Advance config again'
config_later=$(git rev-parse HEAD)
git push -q origin main

for module in config support x; do
  bash "$publisher" "$module" "$first"
  bash "$publisher" "$module" "$first"
done
expect_tag factory/config/v0.1.1 "$config_next"
expect_tag factory/config/v0.1.2 "$config_later"
expect_tag factory/support/v0.1.1 "$support_next"
expect_tag factory/x/v0.1.1 "$x_next"
tags=$(git -C "$origin" tag --list)
[[ $tags == $'factory/config/v0.1.0\nfactory/config/v0.1.1\nfactory/config/v0.1.2\nfactory/support/v0.1.0\nfactory/support/v0.1.1\nfactory/x/v0.1.0\nfactory/x/v0.1.1' ]]

git commit --allow-empty -qm 'Create an unreviewed commit'
if bash "$publisher" config "$first"; then
  echo 'Publishing from outside remote main unexpectedly succeeded' >&2
  exit 1
fi
