#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Rehearse the release flow before merge, without Bazel or credentials:
# - run release_component.sh against a temporary repository whose newest commit
#   edits a workflow file, behind a remote that refuses a tag whose workflow
#   files differ from main;
# - run the workflow's "Push the image by digest" step against a checked-in
#   image layout and check that the layout path is absolute and resolves.
# Run from the repository root, or from Bazel runfiles with the *_RLOCATIONPATH
# variables set.
set -euo pipefail

base=${TEST_SRCDIR:-$PWD}
workflow=$base/${WORKFLOW_RLOCATIONPATH:-.github/workflows/release-components.yml}
releaser=$base/${RELEASE_RLOCATIONPATH:-factory/go-vanity/release_component.sh}
fixture=$base/${LAYOUT_RLOCATIONPATH:-lib/rules/repo/tests/testdata/image_layout}
tmp=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/release-rehearsal.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com

# The tag step. The remote refuses a tag whose commit differs from main under
# .github/workflows, as the tag ruleset does for a token without that permission.
origin=$tmp/origin
git init -q --bare --initial-branch=main "$origin"
git clone -q "$origin" "$tmp/work" 2>/dev/null
mkdir -p "$origin/hooks"
cat >"$origin/hooks/pre-receive" <<'HOOK'
#!/usr/bin/env bash
set -euo pipefail
while read -r _ new ref; do
  [[ $ref == refs/tags/* ]] || continue
  if ! git diff --quiet refs/heads/main "$new^{commit}" -- .github/workflows; then
    printf 'Workflow permission required: %s\n' "$ref" >&2
    exit 1
  fi
done
HOOK
chmod +x "$origin/hooks/pre-receive"

cd "$tmp/work"
mkdir -p factory/a .github/workflows
: >factory/a/f.txt
: >.github/workflows/ci.yml
git add -A
git commit -qm 'chore: add component'
printf 'x\n' >>factory/a/f.txt
git commit -qam 'fix(a): change the component'
printf 'x\n' >>.github/workflows/ci.yml
git commit -qam 'ci: edit a workflow'
git push -q origin main
git fetch -q origin main
git checkout -q --detach origin/main

bash "$releaser" factory/a >/dev/null 2>&1
tagged=$(git --git-dir="$origin" rev-parse 'refs/tags/factory/a/v0.1.0^{commit}')
tip=$(git rev-parse HEAD)
if [[ $tagged != "$tip" ]]; then
  echo 'FAIL: the release tag must target the main tip' >&2
  exit 1
fi

git switch -q main
git mv factory/a factory/b
git commit -qm 'refactor(b): rename the component'
git push -q origin main
git checkout -q --detach origin/main
bash "$releaser" factory/b '' factory/a
bash "$releaser" factory/b '' factory/a
tagged=$(git --git-dir="$origin" rev-parse 'refs/tags/factory/b/v0.1.1^{commit}')
tip=$(git rev-parse HEAD)
if [[ $tagged != "$tip" ]]; then
  echo 'FAIL: the renamed component must continue the old version at the main tip' >&2
  exit 1
fi

# The push step, with the Bazel calls replaced by a stub that reports the
# fixture as Bazel's output directory.
step=$(awk '
  $0 == "      - name: Push the image by digest" { in_step = 1; next }
  in_step && /^      - name:/ { exit }
  in_step && /^        run: \|$/ { in_run = 1; next }
  in_run { sub(/^          /, ""); print }
' "$workflow")
if [[ -z $step ]]; then
  echo 'FAIL: the workflow has no "Push the image by digest" script' >&2
  exit 1
fi
mkdir -p "$tmp/bin" "$tmp/elsewhere"
cat >"$tmp/bin/bazelisk" <<'STUB'
#!/usr/bin/env bash
[[ $1 == info ]] && printf '%s\n' "$FIXTURE_BAZEL_BIN"
exit 0
STUB
chmod +x "$tmp/bin/bazelisk"
cd "$tmp/elsewhere"
: >"$tmp/out"
PATH=$tmp/bin:$PATH FIXTURE_BAZEL_BIN=$fixture COMPONENT=factory/web STAMP=--stamp \
  VERSION=0.1.0 GITHUB_OUTPUT=$tmp/out bash -c "$step" >/dev/null
layout=$(sed -n 's/^layout=//p' "$tmp/out")
digest=$(sed -n 's/^digest=//p' "$tmp/out")
if [[ $layout != /* || ! -f $layout/index.json ]]; then
  echo "FAIL: the push step must resolve an absolute layout with index.json, got '$layout'" >&2
  exit 1
fi
if [[ ! $digest =~ ^sha256:a{64}$ ]]; then
  echo "FAIL: the push step must read the digest from the layout, got '$digest'" >&2
  exit 1
fi
