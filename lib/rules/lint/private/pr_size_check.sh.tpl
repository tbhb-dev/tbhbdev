#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail
git="$PWD/@@GIT@@"
output=$("$PWD/@@COUNTER@@" "$@")
pattern='^\{"code_lines": ([0-9]+), "code_limit": 400, "raw_lines": ([0-9]+), "raw_limit": 1500, "imported_lines": ([0-9]+|null), "failed": ("code"|"raw"|null), "branch_exempt": (true|false)\}$'
[[ $output =~ $pattern ]]
code=${BASH_REMATCH[1]} raw=${BASH_REMATCH[2]} imported=${BASH_REMATCH[3]} failed=${BASH_REMATCH[4]}
branch_exempt=${BASH_REMATCH[5]}
[[ $imported != null ]] || imported=0
echo "pr_size: code=$code/400 raw=$raw/1500 imported=$imported"
if [[ $branch_exempt == true ]]; then
  echo "pr_size: branch $PR_SIZE_HEAD_BRANCH is exempt from the size limit by .github/pr-size-exempt-branches.txt"
fi
status=0
if [[ $failed != null ]]; then
  case $failed in
  '"code"') limit='400 added Code lines' ;;
  '"raw"') limit='1500 raw added lines' ;;
  esac
  if [[ $failed == '"code"' ]] && ((raw > 1500)); then
    limit+=' 1500 raw added lines'
  fi
  echo "pr_size: FAIL: $limit; code=$code/400 raw=$raw/1500; split into stacked PRs" >&2
  status=1
fi
if [[ $branch_exempt == false ]]; then
  added_file=$(mktemp "${TMPDIR:-/tmp}/pr-size-alpha.XXXXXX")
  trap 'rm -f "$added_file"' EXIT
  "$git" -C "$BUILD_WORKSPACE_DIRECTORY" diff -M --diff-filter=A --name-only -z "$1...$2" >"$added_file"
  alpha_added=()
  flat_added=()
  while IFS= read -r -d '' path; do
    case $path in
    factory/cli/tests/test_*.py)
      [[ ${path#factory/cli/tests/} == */* ]] || flat_added+=("$path")
      ;;&
    factory/cli/src/tbhbdev/alpha/*.py | factory/cli/tests/*/alpha/*.py | factory/cli/tests/test_alpha_*.py)
      alpha_added+=("$path")
      ;;
    esac
  done <"$added_file"
  # TEMPORARY gate: remove this check when the alpha package is gone.
  if ((${#alpha_added[@]})); then
    printf 'pr_size: FAIL: temporary alpha-growth gate (removed when the alpha package is gone): do not add new Python files under alpha:\n' >&2
    printf '  %s\n' "${alpha_added[@]}" >&2
    printf 'Place new modules under tbhbdev/<package>/ named for their subject and tests at the mirrored path; bind a new command with one line in alpha/command_modules.py (an edit, not a new file).\n' >&2
    status=1
  fi
  if ((${#flat_added[@]})); then
    printf 'pr_size: FAIL: do not add a flat test file directly in factory/cli/tests/:\n' >&2
    printf '  %s\n' "${flat_added[@]}" >&2
    printf 'Place the new test under factory/cli/tests/unit/ at the path that mirrors the module under test.\n' >&2
    status=1
  fi
fi
exit "$status"
