#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Checks that a push to main publishes the host-health release only when the
# worker changed and its version is not already out. A push that leaves the
# worker alone must never reach the release job, whose concurrency group would
# let it replace a pending release. Runs the workflow's "Check whether the
# worker changed" and "Decide whether to publish" scripts against a temporary
# repository, with the GitHub CLI replaced by a stub. Run from the repository root, or from Bazel
# runfiles with WORKFLOW_RLOCATIONPATH set.
set -euo pipefail

base=${TEST_SRCDIR:-$PWD}
workflow=$base/${WORKFLOW_RLOCATIONPATH:-.github/workflows/ci.yml}
tmp=$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/release-trigger.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

fail() {
  echo "FAIL: $1" >&2
  exit 1
}

# job NAME prints the job's own lines: from its key to the next job.
job() {
  awk -v key="  $1:" '
    $0 == key { in_job = 1; next }
    in_job && /^  [a-z]/ { exit }
    in_job { print }
  ' "$workflow"
}
# step JOB STEP prints the run script of a step in a job.
step() {
  job "$1" | awk -v name="      - name: $2" '
    $0 == name { in_step = 1; next }
    # Read on to the end: an early exit can break the pipe of the first awk.
    /^      - name:/ { in_step = in_run = 0 }
    in_step && /^        run: \|$/ { in_run = 1; next }
    in_run { sub(/^          /, ""); print }
  '
}

changes_job=$(job host-health-changes)
grep -q "github.ref == 'refs/heads/main'" <<<"$changes_job" || fail 'the change check must run on main'
grep -q "github.event_name == 'push'" <<<"$changes_job" || fail 'the change check must run on a push'
! grep -q 'concurrency:' <<<"$changes_job" || fail 'the change check must not share the release concurrency group'

release_job=$(job host-health-release)
grep -q 'needs: host-health-changes' <<<"$release_job" || fail 'the release job must wait for the change check'
grep -q "needs.host-health-changes.outputs.changed == 'true'" <<<"$release_job" ||
  fail 'the release job must run only when the worker changed'
grep -q 'group: host-health-release' <<<"$release_job" || fail 'the release job must serialise on its group'

changes_script=$(step host-health-changes 'Check whether the worker changed')
[[ -n $changes_script ]] || fail 'the workflow has no "Check whether the worker changed" script'
script=$(step host-health-release 'Decide whether to publish')
[[ -n $script ]] || fail 'the workflow has no "Decide whether to publish" script'

export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Test GIT_AUTHOR_EMAIL=test@example.com
export GIT_COMMITTER_NAME=Test GIT_COMMITTER_EMAIL=test@example.com
repo=$tmp/repo
git init -q "$repo"
cd "$repo"
mkdir -p factory/host-health factory/other
: >factory/host-health/f.txt
: >factory/other/f.txt
git add -A
git commit -qm base
before=$(git rev-parse HEAD)
printf 'x\n' >>factory/host-health/f.txt
git commit -qam 'change the worker'
tip=$(git rev-parse HEAD)

mkdir "$tmp/bin"
cat >"$tmp/bin/gh" <<'STUB'
#!/usr/bin/env bash
# `gh release view TAG --json isDraft --jq .isDraft`
case $RELEASE_STATE in
  none) exit 1 ;;
  draft) echo true ;;
  published) echo false ;;
esac
STUB
chmod +x "$tmp/bin/gh"

# changed EVENT BEFORE prints the `changed` output of the change check.
changed() {
  : >"$tmp/out"
  GITHUB_EVENT_NAME=$1 BEFORE=$2 GITHUB_OUTPUT=$tmp/out bash -c "$changes_script" >/dev/null
  sed -n 's/^changed=//p' "$tmp/out"
}

expect_changed() {
  local got
  got=$(changed "$1" "$2")
  [[ $got == "$3" ]] || fail "$1: expected changed=$3, got '$got'"
}

# decide EVENT PUBLISH STATE prints the SKIP value the script exports.
decide() {
  : >"$tmp/env"
  PATH=$tmp/bin:$PATH GITHUB_EVENT_NAME=$1 PUBLISH=$2 RELEASE_STATE=$3 \
    TAG=host-health-v0.1.0 GITHUB_ENV=$tmp/env bash -c "$script" >/dev/null
  sed -n 's/^SKIP=//p' "$tmp/env"
}

expect() {
  local got
  got=$(decide "$1" "$2" "$3")
  [[ $got == "$4" ]] || fail "$1 publish=$2 release=$3: expected SKIP=$4, got '$got'"
}

# An unrelated push never reaches the release job.
other=$(git rev-parse HEAD)
printf 'x\n' >>factory/other/f.txt
git commit -qam 'change something else'
expect_changed push "$before" true
expect_changed push "$other" false
expect_changed push "$tip" false
expect_changed workflow_dispatch "$before" true
expect_changed workflow_dispatch "$tip" true

expect push true none false
expect push true draft false
expect push true published true
expect workflow_dispatch false none false
expect workflow_dispatch true published true

# A draft left by an earlier commit has no tag: it is replaced, never a reason
# to fail. A published release at another commit is left alone.
upload=$(step host-health-release 'Upload the draft')
[[ -n $upload ]] || fail 'the workflow has no "Upload the draft" script'
cat >"$tmp/bin/gh" <<'STUB'
#!/usr/bin/env bash
# Records each call; answers `release view` from RELEASE_STATE and RELEASE_TARGET.
echo "$*" >>"$CALLS"
[[ $1 == release && $2 == view ]] || exit 0
[[ $RELEASE_STATE != none ]] || exit 1
case $* in
  *isDraft*) [[ $RELEASE_STATE == draft ]] && echo true || echo false ;;
  *targetCommitish*) echo "$RELEASE_TARGET" ;;
esac
STUB

# upload STATE TARGET prints the gh calls and the exit status of the script.
upload() {
  : >"$tmp/calls"
  : >"$tmp/env"
  mkdir -p release
  : >release/asset
  local status=0
  PATH=$tmp/bin:$PATH CALLS=$tmp/calls RELEASE_STATE=$1 RELEASE_TARGET=$2 \
    TAG=host-health-v0.1.0 GITHUB_SHA=new GITHUB_ENV=$tmp/env bash -c "$upload" >/dev/null 2>&1 || status=$?
  echo "status=$status"
  cat "$tmp/calls"
}

got=$(upload draft old)
grep -q '^status=0$' <<<"$got" || fail "a stale draft must not fail the publish: $got"
grep -q '^release delete host-health-v0.1.0' <<<"$got" || fail "a stale draft must be deleted: $got"
grep -q '^release create host-health-v0.1.0 --draft --target new' <<<"$got" || fail "a stale draft must be recreated at this commit: $got"
grep -q '^release upload' <<<"$got" || fail "the assets must be uploaded to the new draft: $got"

got=$(upload draft new)
grep -q '^status=0$' <<<"$got" || fail "a draft on this commit must resume: $got"
! grep -q '^release \(delete\|create\)' <<<"$got" || fail "a draft on this commit must be kept: $got"

got=$(upload published old)
! grep -q '^status=0$' <<<"$got" || fail "a published release at another commit must fail: $got"
! grep -q '^release \(delete\|upload\)' <<<"$got" || fail "a published release must not be touched: $got"
