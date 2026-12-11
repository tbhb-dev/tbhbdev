#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# The release flow runs on pull requests that change it, so its next failure
# shows up before merge. Bazel reports output paths relative to its execution
# root; the workflow reads the image index from the checkout, outside that root.
# LAYOUT_RLOCATIONPATH is the layout script the push step and the rehearsal share.
set -euo pipefail
workflow=${TEST_SRCDIR:?}/${WORKFLOW_RLOCATIONPATH:?}
layout_script=${TEST_SRCDIR:?}/${LAYOUT_RLOCATIONPATH:?}

fail() {
  echo "FAIL: $1" >&2
  exit 1
}

# step JOB NAME: the lines of one workflow step.
step() {
  awk -v job="  $1:" -v name="      - name: $2" '
    /^  [a-z-]+:$/ { in_job = ($0 == job) }
    in_job && /^      - name:/ { in_step = ($0 == name) }
    in_job && in_step { print }
  ' "$workflow"
}

# step_has JOB NAME TEXT: whether the step mentions TEXT.
step_has() {
  local lines
  lines=$(step "$1" "$2")
  [[ $lines == *"$3"* ]]
}

if grep -q 'permission-workflows:' "$workflow"; then
  echo 'FAIL: the release App token must never request workflows permission' >&2
  exit 1
fi

# The workflow runs on pull requests that change the flow, apart from main's queue.
pr=$(awk '/^  pull_request:/ { on = 1; next } on && /^  [a-z_]+:/ { exit } on { print }' "$workflow")
for path in .github/workflows/release-components.yml factory/go-vanity/release_component.sh \
  .github/release-layout.sh .github/release-image.sh 'factory/*/container/**'; do
  [[ $pr == *"- '$path'"* ]] || fail "pull_request must list the path $path"
done
grep -q "github.event_name == 'pull_request' && github.ref" "$workflow" ||
  fail 'a pull request run must not share the concurrency group of main'

# The rehearsal runs the tag script against a temporary repository, and builds
# every image index and resolves its layout as the push step does.
step_has scripts 'Tag a component in a temporary repository' 'release_component_test' ||
  fail 'the scripts rehearsal must run the tag script test'
step_has rehearse 'Build the image index' 'container:image_multiarch' ||
  fail 'the rehearsal must build the image index'
step_has rehearse 'Resolve the image layout' 'release-layout.sh' ||
  fail 'the rehearsal must resolve the layout with the push step script'
step_has image 'Push the image by digest' 'release-layout.sh' ||
  fail 'the push step must resolve the layout with release-layout.sh'

# The layout script, against a fake bazelisk.
work=$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/release-layout.XXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/out/factory/a/container/image_multiarch"
# shellcheck disable=SC2016 # The fake expands the variable when it runs.
printf '#!/usr/bin/env bash\necho "$FAKE_BAZEL_BIN"\n' >"$work/bin/bazelisk"
chmod +x "$work/bin/bazelisk"
digest="sha256:$(printf 'a%.0s' {1..64})"
layout() { PATH="$work/bin:$PATH" FAKE_BAZEL_BIN=$1 bash "$layout_script" factory/a; }

if layout "$work/out" 2>/dev/null; then fail 'a layout without index.json must fail'; fi
printf '{"manifests":[{"digest":"%s"}]}' "$digest" >"$work/out/factory/a/container/image_multiarch/index.json"
got=$(layout "$work/out")
want="layout=$work/out/factory/a/container/image_multiarch"$'\n'"digest=$digest"
[[ $got == "$want" ]] || fail "the layout script printed '$got'"
# A relative Bazel bin resolves from the wrong directory, so it must fail even
# when the index happens to exist relative to the current directory.
cd "$work"
if layout out 2>/dev/null; then fail 'a relative layout path must fail'; fi
printf '{"manifests":[{"digest":"nope"}]}' >"$work/out/factory/a/container/image_multiarch/index.json"
if layout "$work/out" 2>/dev/null; then fail 'a malformed digest must fail'; fi
