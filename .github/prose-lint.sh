#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -eo pipefail

mode=${1:?expected all, vale, rumdl, or test-tool}
shift

debt=()
load_debt() {
  local path
  while IFS= read -r path || [[ -n $path ]]; do
    [[ -z $path || $path == \#* ]] && continue
    if [[ $path != *.md || ! -f $path ]]; then
      printf 'Prose skip list entry must name an existing Markdown file: %s\n' "$path" >&2
      exit 1
    fi
    debt+=("$path")
  done <.github/prose-lint-debt.txt
  if ((${#debt[@]})); then
    git --literal-pathspecs ls-files --error-unmatch -- "${debt[@]}" >/dev/null
  fi
}

files=()
select_file() {
  local path=${1#./} skip
  path=${path#"$PWD"/}
  for skip in "${debt[@]}"; do
    [[ $path == "$skip" ]] && return 0
  done
  files+=("$1")
}

# Runs a pinned tool through Bazel from the current directory, so the hooks and
# the tests read the same Vale and rumdl pins.
run_pinned() {
  local label=$1
  shift
  bazel run --noshow_progress --ui_event_filters=-info \
    --run_under="cd $(printf '%q' "$PWD") &&" "$label" -- "$@"
}

lint_vale() {
  # The pinned archives unpack into the ignored .vale/ folders, as `vale sync` would.
  bazel run --noshow_progress --ui_event_filters=-info //:vale_sync
  run_pinned @tbhb_rules_vale//:vale --no-wrap "${files[@]}"
}

case $mode in
all)
  load_debt
  bazel test //:rumdl_test //:vale_test //:cspell_test
  ;;
test-tool)
  # Runs inside a Bazel test tree: the tool path is the first argument, resolved in
  # the runfiles. The skip list is read as is, because the checked copy of the tree
  # has no Git index. Listed files stay in the tree, so links to them still
  # resolve, but the tool never lints them: Vale's file arguments drop them, and
  # rumdl's `.` and cspell's `**` become the unlisted Markdown files. Vale's --no-exit would hide
  # findings from the test, so it is dropped.
  tool=${RUNFILES_DIR:-${TEST_SRCDIR:?run this from a Bazel target}}/${1:?missing tool}
  shift
  while IFS= read -r path || [[ -n $path ]]; do
    [[ -z $path || $path == \#* ]] && continue
    debt+=("$path")
  done <.github/prose-lint-debt.txt
  args=()
  for arg; do
    if [[ $arg == --no-exit ]]; then
      continue
    elif [[ $arg == . || $arg == '**' ]]; then
      find . -path ./.git -prune -o -name '*.md' -print0 | LC_ALL=C sort -z >"$TEST_TMPDIR/markdown"
      while IFS= read -r -d '' path; do
        select_file "$path"
      done <"$TEST_TMPDIR/markdown"
      args+=("${files[@]}")
      continue
    fi
    for path in "${debt[@]}"; do
      [[ $arg == "$path" ]] && continue 2
    done
    args+=("$arg")
  done
  exec "$tool" "${args[@]}"
  ;;
vale)
  load_debt
  for path; do
    select_file "$path"
  done
  if ((${#files[@]})); then
    lint_vale
  fi
  ;;
rumdl)
  load_debt
  if (($#)); then
    run_pinned @tbhb_rules_rumdl//:rumdl check -- "$@"
  fi
  ;;
*)
  printf 'Unknown prose lint mode: %s\n' "$mode" >&2
  exit 2
  ;;
esac
