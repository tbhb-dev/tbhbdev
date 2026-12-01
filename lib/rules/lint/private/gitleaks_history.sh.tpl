#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Scans the workspace's git history with gitleaks. Generated from
# gitleaks_history.sh.tpl; the @@NAME@@ markers are filled in at analysis
# time. Run with `bazel run`. A shallow clone scans only the commits it has.
# Arguments go to `gitleaks git` before the path, so `--log-opts=HEAD` limits
# the scan to the checked-out branch; without it gitleaks scans every ref.
# With `--staged` it scans the index, which holds no commits, so the checks
# on the commits scanned are skipped.

set -euo pipefail

runfiles=$PWD
tool="$runfiles/@@TOOL@@"
git_dir="$runfiles/@@GIT_DIR@@"
config=@@CONFIG@@
# Set by gitleaks_history_test: the test has no BUILD_WORKSPACE_DIRECTORY, so
# it finds the checkout through the config's symlink in the runfiles.
test_mode=@@TEST_MODE@@

export PATH="$git_dir:$PATH"
export GIT_CONFIG_NOSYSTEM=1
export GIT_CONFIG_GLOBAL=/dev/null

revs=HEAD
if [[ -n $test_mode ]]; then
  # The range is the only thing that varies between runs, so it is the test's
  # cache key: Bazel reruns the scan only when the range changes.
  range=${GITLEAKS_HISTORY_RANGE:-}
  if [[ ! $range =~ ^[0-9a-f]{40,64}\.\.[0-9a-f]{40,64}$ ]]; then
    echo "gitleaks_history: FAIL: set GITLEAKS_HISTORY_RANGE to BASE..HEAD as full commit IDs (bazel test --test_env=GITLEAKS_HISTORY_RANGE=...), got '$range'" >&2
    exit 1
  fi
  revs=$range
  if [[ -n ${BUILD_WORKSPACE_DIRECTORY:-} ]]; then
    workspace=$BUILD_WORKSPACE_DIRECTORY
  else
    if [[ -z $config ]]; then
      echo "gitleaks_history: FAIL: the test needs a config to find the checkout through" >&2
      exit 1
    fi
    link=$runfiles/$config
    while [[ -L $link ]]; do
      link_dir=$(cd "$(dirname "$link")" && pwd)
      link=$(readlink "$link")
      [[ $link = /* ]] || link=$link_dir/$link
    done
    workspace=$(dirname "$link")
  fi
  cd "$workspace"
  set -- "--log-opts=--diff-merges=first-parent $revs" "$@"
else
  cd "${BUILD_WORKSPACE_DIRECTORY:?run this target with bazel run}"
fi

staged=
for arg in "$@"; do
  if [[ $arg == --staged ]]; then
    staged=1
  fi
done

head=${revs##*..}
if [[ -z $staged ]] && ! git rev-parse --verify --quiet "$head^{commit}" >/dev/null; then
  echo "gitleaks_history: FAIL: the repository has no commits to scan" >&2
  exit 1
fi
if [[ -n $test_mode ]] && ! git rev-parse --verify --quiet "${revs%%..*}^{commit}" >/dev/null; then
  echo "gitleaks_history: FAIL: the base of $revs is not a commit in this clone; check out with full history" >&2
  exit 1
fi

args=(git --verbose --redact --no-banner)
if [[ -n $config ]]; then
  args+=(--config "$config")
fi

log=$(mktemp "${TMPDIR:-/tmp}/gitleaks-history.XXXXXX")
history=$(mktemp "${TMPDIR:-/tmp}/gitleaks-history.XXXXXX")
trap 'rm -f "$log" "$history"' EXIT
# To a file, not a pipe, so gitleaks' own exit status survives.
status=0
"$tool" "${args[@]}" "$@" . >"$log" 2>&1 || status=$?
cat "$log"
if ((status != 0)); then
  exit "$status"
fi

# gitleaks exits 0 when its git invocation fails, after scanning nothing.
# Only additions need a scan. Numstat avoids patch headers and deletions;
# rename detection keeps unchanged renames at zero additions. Binary rows
# have unknown added counts (-), so conservatively require a scan.
if [[ -z $staged ]] && ! grep -Eq '[1-9][0-9]* commits scanned' "$log"; then
  if ! git log --format= --numstat --find-renames "$revs" >"$history"; then
    echo "gitleaks_history: FAIL: git cannot read the history that gitleaks scanned 0 commits of" >&2
    exit 1
  fi
  if awk '$1 == "-" || $1 + 0 > 0 { found = 1 } END { exit !found }' "$history"; then
    echo "gitleaks_history: FAIL: gitleaks scanned 0 commits of a history with added content, which proves nothing" >&2
    exit 1
  fi
  echo "gitleaks_history: the history holds no added content to scan"
fi
