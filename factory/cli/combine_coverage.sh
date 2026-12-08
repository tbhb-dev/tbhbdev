#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

coverage="$PWD/$1"
export RUNFILES_DIR="${RUNFILES_DIR:-${PWD%/*}}"
cd "${BUILD_WORKSPACE_DIRECTORY:?Run this target with bazel run}"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT

deadline=$(command -v timeout || command -v gtimeout)
run_bazel() { "$deadline" --foreground --kill-after=20s 25m bazelisk "$@"; }

run_bazel query 'kind("^py_test rule$", //factory/cli/tests/...)' >"$temp/targets"
test -s "$temp/targets"

# Each test target records raw branch arcs itself, so this run has the action
# keys of the CI shards and reuses their cached results. Keep the arcs from
# each test until the single coverage.py report.
test_status=0
# Download the raw coverage files so they can be read from local paths.
run_bazel test --config=ci --remote_download_regex='.*/test\.outputs/\.coverage$' \
  --target_pattern_file="$temp/targets" \
  --build_event_json_file="$temp/events.json" ||
  test_status=$?

echo 'Ten slowest targets (milliseconds)'
jq -rs '[.[] | select(.testSummary.firstStartTimeMillis) |
  [((.testSummary.lastStopTimeMillis | tonumber) -
    (.testSummary.firstStartTimeMillis | tonumber)), .id.testSummary.label]] |
  sort_by(.[0]) | reverse | .[:10][] | @tsv' "$temp/events.json"
((test_status == 0)) || exit "$test_status"

logs=$(run_bazel info --config=ci bazel-testlogs)
# Read the artifacts from this invocation. Old shard directories can still
# exist in bazel-testlogs after a shard count changes.
jq -r '
  select(.testResult) |
  [.testResult.testActionOutput[] |
    select(.name == "test.outputs/.coverage" and (.uri | startswith("file://")))] |
  if length == 1 then .[0].uri | ltrimstr("file://")
  else error("Expected one local branch coverage file per test action")
  end
' "$temp/events.json" >"$temp/reports"
test -s "$temp/reports"
i=0
while IFS= read -r report; do
  ((i += 1))
  cp "$report" "$temp/.coverage.$i"
done <"$temp/reports"

cd factory/cli
# A cached test result can come from a commit that still had a module this
# commit deleted. Its raw data names the module, and coverage.py fails with
# "No source for code" on it. --ignore-errors drops such files from the reports.
export COVERAGE_FILE="$temp/.coverage"
"$coverage" combine "$temp"
"$coverage" json --ignore-errors --fail-under=0 --include='src/tbhbdev/*' -o "$temp/report.json"

# Pull requests report coverage. Strict runs also require data for every file.
fail_under=100
if [[ ${GITHUB_EVENT_NAME:-} == pull_request ]]; then
  fail_under=0
else
  find src/tbhbdev -type f -name '*.py' | LC_ALL=C sort >"$temp/source"
  jq -r '.files | keys[]' "$temp/report.json" | LC_ALL=C sort >"$temp/measured"
  diff -u "$temp/source" "$temp/measured"
fi

if [[ -n ${CLI_COVERAGE_BASELINE:-} ]]; then
  jq '
    .files | to_entries
    | map({
        package: (.key | sub("/[^/]+$"; "") | ltrimstr("src/") | gsub("/"; ".")),
        summary: .value.summary
      })
    | group_by(.package)
    | map({
        key: .[0].package,
        value: (map(.summary) | {
          covered_lines: (map(.covered_lines) | add),
          num_statements: (map(.num_statements) | add),
          covered_branches: (map(.covered_branches) | add),
          num_branches: (map(.num_branches) | add)
        })
      })
    | from_entries
  ' "$temp/report.json" >"$CLI_COVERAGE_BASELINE"
fi

"$coverage" lcov --ignore-errors --fail-under=0 --include='src/tbhbdev/*' -o "$logs/factory/cli/coverage.lcov"
"$coverage" report --ignore-errors --fail-under="$fail_under" --include='src/tbhbdev/*'
