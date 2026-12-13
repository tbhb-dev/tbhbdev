#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

releaser="$TEST_SRCDIR/$RELEASE_RLOCATIONPATH"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com

origin="$TEST_TMPDIR/origin"
git init -q --bare --initial-branch=main "$origin"
git clone -q "$origin" "$TEST_TMPDIR/work"
cd "$TEST_TMPDIR/work"

# Model the tag ruleset and the refusal to tag an older workflow revision.
mkdir -p "$origin/hooks"
cat >"$origin/hooks/pre-receive" <<'HOOK'
#!/usr/bin/env bash
set -euo pipefail
while read -r old new ref; do
  [[ $ref == refs/tags/* ]] || continue
  if [[ $old =~ [^0] || ${RELEASE_WRITER:-} != yes ]]; then
    printf 'Protected tag refused: %s\n' "$ref" >&2
    exit 1
  fi
  if ! git diff --quiet refs/heads/main "$new^{commit}" -- .github/workflows; then
    printf 'Workflow permission required: %s\n' "$ref" >&2
    exit 1
  fi
done
HOOK
chmod +x "$origin/hooks/pre-receive"

release() {
  git fetch -q origin main
  git checkout -q --detach origin/main
  RELEASE_WRITER=yes bash "$releaser" "$@"
}
change() { # <path> <subject> [body]
  git fetch -q origin main
  git checkout -q -B main origin/main
  printf 'x\n' >>"$1"
  git add -A
  git commit -qm "$2" ${3:+-m "$3"}
  git push -q origin main
}
tags() { git -C "$origin" tag --list; }
latest() { git -C "$origin" for-each-ref --count=1 --sort=-version:refname --format='%(refname:short)' 'refs/tags/factory/a/v*'; }
peeled() { git -C "$origin" rev-parse "refs/tags/$1^{commit}"; }

mkdir -p factory/a factory/b
: >factory/a/f.txt
: >factory/b/f.txt
git add -A
git commit -qm 'chore: add components'
git push -q origin main

# A credential outside the release App cannot create a tag, and no local tag stays.
if out=$(bash "$releaser" factory/a 2>&1); then
  echo 'Releasing with an ordinary credential unexpectedly succeeded' >&2
  exit 1
fi
[[ $out == *'Protected tag refused: refs/tags/factory/a/v0.1.0'* ]]
got=$(git tag --list)
[[ -z $got ]]

# Each component's first release is v0.1.0.
release factory/a
release factory/b
git checkout -q main
got=$(tags)
[[ $got == $'factory/a/v0.1.0\nfactory/b/v0.1.0' ]]
got=$(git -C "$origin" cat-file -t refs/tags/factory/a/v0.1.0)
[[ $got == tag ]]

# A merge releases only the component it touches, and a rerun adds no tag.
change factory/a/f.txt 'fix(a): first change (#1)'
out=$(release factory/b)
[[ $out == *'No releasable'* ]]
release factory/a
out=$(release factory/a)
[[ $out == *'No releasable'* ]]
got=$(tags)
[[ $got == $'factory/a/v0.1.0\nfactory/a/v0.1.1\nfactory/b/v0.1.0' ]]

# Docs and tests alone do not release.
change factory/a/README.md 'docs(a): words (#2)'
out=$(release factory/a)
[[ $out == *'No releasable'* ]]

# fix bumps the patch; the notes list each merged pull request.
change factory/a/f.txt 'fix(a): second change (#3)'
change factory/a/f.txt 'chore(a): third change (#4)'
chore=$(git rev-parse HEAD)
release factory/a
got=$(tags)
[[ $got == $'factory/a/v0.1.0\nfactory/a/v0.1.1\nfactory/a/v0.1.2\nfactory/b/v0.1.0' ]]
got=$(peeled factory/a/v0.1.2)
[[ $got == "$chore" ]]
notes=$(git -C "$origin" tag -l --format='%(contents)' factory/a/v0.1.2)
[[ $notes == *'- fix(a): second change (#3)'* && $notes == *'- chore(a): third change (#4)'* ]]
[[ $notes != *'first change'* && $notes != *'words'* ]]

# feat bumps the minor and resets the patch.
change factory/a/f.txt 'feat(a): add a thing (#5)'
release factory/a
got=$(latest)
[[ $got == factory/a/v0.2.0 ]]

# Breaking bumps the minor while the major is 0, by bang or by footer.
change factory/a/f.txt 'feat(a)!: reshape (#6)'
release factory/a
got=$(latest)
[[ $got == factory/a/v0.3.0 ]]
change factory/a/f.txt 'fix(a): reshape again (#7)' 'BREAKING CHANGE: it moved'
release factory/a
got=$(latest)
[[ $got == factory/a/v0.4.0 ]]

# From 1.0.0 on, breaking bumps the major, feat the minor, fix the patch.
git checkout -q --detach origin/main
git -c user.name=R -c user.email=r@example.com tag -a factory/a/v1.0.0 -m one
RELEASE_WRITER=yes git push -q origin refs/tags/factory/a/v1.0.0
git checkout -q main
change factory/a/f.txt 'fix(a): patch (#8)'
change factory/a/f.txt 'refactor(a)!: break (#9)'
change factory/a/f.txt 'feat(a): feature (#10)'
release factory/a
got=$(latest)
[[ $got == factory/a/v2.0.0 ]]
change factory/a/f.txt 'feat(a): feature (#11)'
release factory/a
got=$(latest)
[[ $got == factory/a/v2.1.0 ]]
change factory/a/f.txt 'fix(a): patch (#12)'
release factory/a
got=$(latest)
[[ $got == factory/a/v2.1.1 ]]
got=$(tags)
[[ $got == *$'\nfactory/b/v0.1.0' && $got != *factory/b/v0.1.1* ]]

# A component change can include a workflow edit that main has since updated.
git checkout -qb workflow-change
mkdir -p .github/workflows
printf 'name: release\n' >.github/workflows/release.yml
printf 'x\n' >>factory/a/f.txt
git add -A
git commit -qm 'fix(a): change the component and workflow'
git checkout -q main
git merge -q --no-ff -m 'fix(a): change the component and workflow (#13)' workflow-change
git push -q origin main
change .github/workflows/release.yml 'fix(ci): update the release workflow (#14)'
tip=$(git rev-parse HEAD)
release factory/a
got=$(peeled factory/a/v2.1.2)
[[ $got == "$tip" ]]
notes=$(git -C "$origin" tag -l --format='%(contents)' factory/a/v2.1.2)
[[ $notes == *'- fix(a): change the component and workflow (#13)'* ]]
[[ $notes != *'update the release workflow'* ]]
out=$(release factory/a)
[[ $out == *'No releasable'* ]]

# A component's Compose file counts as part of the component: a tag that
# predates it gets a new tag at the tip, and without the path it would not.
mkdir -p factory/c ops/apps/c
: >factory/c/f.txt
git checkout -q main
git add -A
git commit -qm 'chore: add component c'
git push -q origin main
release factory/c ops/apps/c/compose.yaml
change ops/apps/c/compose.yaml 'fix(ops): add the c Compose file (#15)'
out=$(release factory/c)
[[ $out == *'No releasable'* ]]
release factory/c ops/apps/c/compose.yaml
tip=$(git rev-parse HEAD)
got=$(peeled factory/c/v0.1.1)
[[ $got == "$tip" ]]
notes=$(git -C "$origin" tag -l --format='%(contents)' factory/c/v0.1.1)
[[ $notes == *'- fix(ops): add the c Compose file (#15)'* ]]

# Additional Compose files count toward the same component when passed.
mkdir -p ops/apps/c-ios
change ops/apps/c-ios/compose.yaml 'fix(ops): add the c-ios Compose file (#16)'
release factory/c ops/apps/c/compose.yaml ops/apps/c-ios/compose.yaml
tip=$(git rev-parse HEAD)
got=$(peeled factory/c/v0.1.2)
[[ $got == "$tip" ]]
notes=$(git -C "$origin" tag -l --format='%(contents)' factory/c/v0.1.2)
[[ $notes == *'- fix(ops): add the c-ios Compose file (#16)'* ]]

# A checkout that is not origin/main is refused.
git checkout -q main
git commit --allow-empty -qm 'Unreviewed'
if bash "$releaser" factory/a; then
  echo 'Releasing from outside remote main unexpectedly succeeded' >&2
  exit 1
fi
