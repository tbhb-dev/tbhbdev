#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Checks that a push to main publishes the host-health release only when the
# worker changed and its version is not already out. Runs the workflow's
# "Decide whether to publish" script against a temporary repository, with the
# GitHub CLI replaced by a stub. Run from the repository root, or from Bazel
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

# The job's own lines: from its key to the next job.
job=$(awk '
  $0 == "  host-health-release:" { in_job = 1; next }
  in_job && /^  [a-z]/ { exit }
  in_job { print }
' "$workflow")
grep -q "github.ref == 'refs/heads/main'" <<<"$job" || fail 'the release job must run on main'
grep -q "github.event_name == 'push'" <<<"$job" || fail 'the release job must run on a push'

script=$(awk '
  $0 == "      - name: Decide whether to publish" { in_step = 1; next }
  in_step && /^      - name:/ { exit }
  in_step && /^        run: \|$/ { in_run = 1; next }
  in_run { sub(/^          /, ""); print }
' "$workflow")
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

# decide EVENT PUBLISH BEFORE STATE prints the SKIP value the script exports.
decide() {
  : >"$tmp/env"
  PATH=$tmp/bin:$PATH GITHUB_EVENT_NAME=$1 PUBLISH=$2 BEFORE=$3 RELEASE_STATE=$4 \
    TAG=host-health-v0.1.0 GITHUB_ENV=$tmp/env bash -c "$script" >/dev/null
  sed -n 's/^SKIP=//p' "$tmp/env"
}

expect() {
  local got
  got=$(decide "$1" "$2" "$3" "$4")
  [[ $got == "$5" ]] || fail "$1 publish=$2 release=$4: expected SKIP=$5, got '$got'"
}

expect push true "$before" none false
expect push true "$before" draft false
expect push true "$before" published true
expect push true "$tip" none true
expect workflow_dispatch false "$before" none false
expect workflow_dispatch true "$before" published true
