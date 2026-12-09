#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

coverage="$PWD/$1"
export RUNFILES_DIR="${RUNFILES_DIR:-${PWD%/*}}"
cd "${BUILD_WORKSPACE_DIRECTORY:?Run this target with bazel run}"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT

coverage_scope=(--include='src/tbhbdev/*' --omit='src/tbhbdev/testing/*')

deadline=$(command -v timeout || command -v gtimeout)
run_bazel() { "$deadline" --foreground --kill-after=20s 25m bazelisk "$@"; }

if [[ -n ${COVERAGE_TARGETS:-} ]]; then
  select_targets() {
    awk -v neg="$1" '
      NF && (neg ? /^-/ : !/^-/) {
        t = neg ? substr($0, 2) : $0
        if (!neg && t ~ /^(@@)?\/\/(\.\.\.|factory\/(\.\.\.|cli\/\.\.\.))$/)
          print "//factory/cli/tests/..."
        else if (t ~ /^(@@)?\/\/factory\/cli\/tests([/:].*)?$/)
          print t
      }
    ' "$COVERAGE_TARGETS" | LC_ALL=C sort -u | jq -Rr '@json' | paste -sd ' ' -
  }
  positive=$(select_targets 0)
  excluded=$(select_targets 1)
  if [[ -n $positive ]]; then
    if [[ -n $excluded ]]; then
      query="kind(\"^py_test rule$\", //factory/cli/tests/... intersect (set($positive) except set($excluded)))"
    else
      query="kind(\"^py_test rule$\", //factory/cli/tests/... intersect set($positive))"
    fi
    run_bazel query "$query" >"$temp/targets"
  else
    : >"$temp/targets"
  fi
else
  run_bazel query 'kind("^py_test rule$", //factory/cli/tests/...)' >"$temp/targets"
  test -s "$temp/targets"
fi

logs=$(run_bazel info --config=ci bazel-testlogs)

if [[ -s $temp/targets ]]; then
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
  # The diff below still fails on any source file with no measured data.
  export COVERAGE_FILE="$temp/.coverage"
  "$coverage" combine "$temp"
  "$coverage" json --ignore-errors --fail-under=0 "${coverage_scope[@]}" -o "$temp/report.json"
  mkdir -p "$logs/factory/cli"
  "$coverage" lcov --ignore-errors --fail-under=0 "${coverage_scope[@]}" -o "$logs/factory/cli/coverage.lcov"
else
  cd factory/cli
  printf '{"files":{}}\n' >"$temp/report.json"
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

if [[ -n ${COVERAGE_TARGETS:-} ]]; then
  head=${HEAD_SHA:-HEAD}
  base=${BASE_SHA:-${head}^}
  merge_base=$(git merge-base -- "$base" "$head")
  python3 -I - "$merge_base" "$head" "$temp/report.json" <<'PY'
import json
import re
import subprocess
import sys
import tokenize
from pathlib import Path

merge_base, head, report_path = sys.argv[1:4]
report = json.loads(Path(report_path).read_text())
files = report.get("files", {})

diff = subprocess.check_output(
    [
        "git", "diff", "--relative", "-U0", "--diff-filter=AMR",
        merge_base, head, "--", "src/tbhbdev/*.py", "src/tbhbdev/**/*.py",
        ":(exclude,glob)src/tbhbdev/testing/**",
    ],
    text=True,
)

changed: dict[str, set[int]] = {}
current: str | None = None
hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
for line in diff.splitlines():
    if line.startswith("+++ b/"):
        current = line[6:]
    elif line.startswith("+++ "):
        current = None
    elif current is not None:
        match = hunk_re.match(line)
        if match:
            start = int(match.group(1))
            count = int(match.group(2) or "1")
            if count > 0:
                changed.setdefault(current, set()).update(range(start, start + count))

non_code = {
    tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.ENCODING,
    tokenize.ENDMARKER, tokenize.INDENT, tokenize.DEDENT,
}

failures: list[tuple[str, list[int]]] = []
branch_failures: list[tuple[str, list[tuple[int, int]]]] = []
total_lines = 0
covered_lines = 0

for path, lines in sorted(changed.items()):
    if path in files:
        info = files[path]
        missing = set(info.get("missing_lines", []))
        executed = set(info.get("executed_lines", []))
        relevant = lines & (missing | executed)
        uncovered = sorted(relevant & missing)
        missing_branches = sorted(
            (s, d) for s, d in info.get("missing_branches", []) if s in lines
        )
        if missing_branches:
            branch_failures.append((path, missing_branches))
    else:
        with tokenize.open(path) as handle:
            code_lines = {
                t.start[0] for t in tokenize.generate_tokens(handle.readline)
                if t.type not in non_code
            }
        relevant = lines & code_lines
        uncovered = sorted(relevant)
    total_lines += len(relevant)
    covered_lines += len(relevant) - len(uncovered)
    if uncovered:
        failures.append((path, uncovered))

pct = 100.0 if total_lines == 0 else 100.0 * covered_lines / total_lines
print(f"Patch coverage: {pct:.1f}% ({covered_lines}/{total_lines} changed lines)")

for path, uncovered in failures:
    joined = ", ".join(map(str, uncovered))
    print(f"Uncovered changed lines in {path}: {joined}", file=sys.stderr)
for path, arcs in branch_failures:
    joined = ", ".join(f"{s}->{d}" for s, d in arcs)
    print(f"Uncovered changed branches in {path}: {joined}", file=sys.stderr)
if failures or branch_failures:
    sys.exit(1)
PY
else
  fail_under=100
  if [[ ${GITHUB_EVENT_NAME:-} == pull_request ]]; then
    fail_under=0
  else
    find src/tbhbdev -path src/tbhbdev/testing -prune -o -type f -name '*.py' -print |
      LC_ALL=C sort >"$temp/source"
    jq -r '.files | keys[]' "$temp/report.json" | LC_ALL=C sort >"$temp/measured"
    diff -u "$temp/source" "$temp/measured"
  fi
  "$coverage" report --ignore-errors --fail-under="$fail_under" "${coverage_scope[@]}"
fi
