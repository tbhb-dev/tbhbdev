#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail
runfiles=$PWD
checker=${PR_SIZE:-${TEST_SRCDIR:?}/${CHECKER_RLOCATIONPATH:?}}
counter=${TEST_SRCDIR:?}/${COUNTER_RLOCATIONPATH:?}
git=${TEST_SRCDIR:+${TEST_SRCDIR}/${GIT_RLOCATIONPATH}}
git=${git:-git}
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TEMPLATE_DIR=''
scratch=$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/pr-size-test.XXXXXX")
trap 'rm -rf "$scratch"' EXIT
new_repo() {
  mkdir "$scratch/$1"
  cd "$scratch/$1"
  "$git" init -q
  "$git" -c user.name=test -c user.email=test@example.invalid commit -qm base --allow-empty
  base=$("$git" rev-parse HEAD)
}
commit() {
  "$git" add -A
  "$git" -c user.name=test -c user.email=test@example.invalid commit -qm change
}
lines() { awk -v n="$1" -v text="$2" 'BEGIN {for (i=0; i<n; i++) print text}'; }
check() {
  local expected=$1 code=$2 raw=$3 imported=${4:-0} status=0 output
  local head_branch=${5:-} policy_base=${6:-}
  local repo=$PWD
  output=$(cd "$runfiles" && PR_SIZE_HEAD_BRANCH="$head_branch" PR_SIZE_POLICY_BASE="$policy_base" \
    BUILD_WORKSPACE_DIRECTORY="$repo" "$checker" "$base" HEAD 2>&1) || status=$?
  echo "$output"
  [[ $status == "$expected" && $output == *"code=$code/400 raw=$raw/1500 imported=$imported"* ]] || exit 1
  if ((expected)); then
    [[ $output == *'split into stacked PRs'* && $output != *'is exempt'* ]]
    if ((code > 400)); then [[ $output == *'400 added Code lines'* ]]; fi
    if ((raw > 1500)); then [[ $output == *'1500 raw added lines'* ]]; fi
  elif [[ -n $head_branch ]]; then
    [[ $output == *"branch $head_branch is exempt from the size limit by .github/pr-size-exempt-branches.txt"* ]]
  fi
}
count_json() {
  local code=$1 raw=$2 failed=$3 output
  local repo=$PWD
  output=$(cd "$runfiles" && BUILD_WORKSPACE_DIRECTORY="$repo" "$counter" "$base" HEAD)
  echo "$output"
  [[ $output == "{\"code_lines\": $code, \"code_limit\": 400, \"raw_lines\": $raw, \"raw_limit\": 1500, \"imported_lines\": null, \"failed\": $failed, \"branch_exempt\": false}" ]]
}
new_repo code_limit
lines 400 'x = 1' >source.py
commit
check 0 400 400
count_json 400 400 null
lines 401 'x = 1' >source.py
commit
check 1 401 401
count_json 401 401 '"code"'
new_repo branch_policy
mkdir .github
printf '# Cleanup exemption\n\nagent/cleanup-*' >.github/pr-size-exempt-branches.txt
commit
policy_base=$("$git" rev-parse HEAD)
lines 401 'x = 1' >source.py
printf '\nagent/self-exempt\n' >>.github/pr-size-exempt-branches.txt
commit
check 0 401 401 0 agent/cleanup-module "$policy_base"
check 1 401 401 0 agent/other "$policy_base"
check 1 401 401 0 agent/self-exempt "$policy_base"
new_repo frozen_source
lines 600 'x = 1' >source.py
lines 600 'x = 1 + 1' >rewrite.py
commit
frozen=$("$git" rev-parse HEAD)
clone=$PWD
check_import() {
  GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="url.file://$clone.insteadOf" \
    GIT_CONFIG_VALUE_0=https://github.com/example/source.git check "$@"
}
new_repo import
mkdir project
cp "$clone/source.py" project/
printf 'repo = "example/source"\ncommit = "%s"\ndest = "project"\n[copy]\n"source.py" = "project/source.py"\n' \
  "$frozen" >project/IMPORT-MAP.toml
commit
check_import 0 0 0 605
cat >>project/IMPORT-MAP.toml <<'EOF'
[rewrite."rewrite.py"]
dest = "project/rewrite.py"
replace = [["x", "y"], ["y", "z"], ["1", "2"]]
EOF
lines 600 'z = 2 + 2' >project/rewrite.py
commit
check_import 0 0 0 1208
printf 'extra = 3\n' >>project/rewrite.py
commit
check_import 1 601 601 608
lines 600 'z = 2 + 2' >project/rewrite.py
cp project/rewrite.py outside.py
commit
check_import 1 600 600 1208
cp project/IMPORT-MAP.toml "$scratch/valid-map"
sed 's|dest = "project/rewrite.py"|dest = "outside.py"|' "$scratch/valid-map" >project/IMPORT-MAP.toml
rm project/rewrite.py
commit
check_import 1 1200 1208 0
mv outside.py project/rewrite.py
mkdir project/nested
cp "$scratch/valid-map" project/nested/IMPORT-MAP.toml
rm project/IMPORT-MAP.toml
commit
check_import 1 1200 1208 0
rm project/nested/IMPORT-MAP.toml
mv "$scratch/valid-map" project/IMPORT-MAP.toml
printf '\n[rewrite."missing.py"]\ndest = "project/missing.py"\nreplace = [["old", 42]]\n' >>project/IMPORT-MAP.toml
commit
check_import 1 1200 1212 0
new_repo raw_limit
lines 1500 'key: value' >config.yaml
commit
check 0 0 1500
lines 1501 'key: value' >config.yaml
commit
check 1 0 1501
new_repo free_lines
lines 2000 'x = 1' >source.py
commit
base=$("$git" rev-parse HEAD)
{
  lines 401 '# comment'
  lines 401 ''
} >source.py
commit
check 0 0 802
# A moved file counts its edits, not its whole length.
new_repo moved_files
lines 2000 'x = 1' >source.py
lines 2000 'y = 2' >other.py
commit
base=$("$git" rev-parse HEAD)
mkdir moved
"$git" mv source.py moved/source.py
commit
check 0 0 0
count_json 0 0 null
"$git" reset -q --hard "$base"
mkdir moved
"$git" mv source.py moved/source.py
"$git" mv other.py moved/other.py
lines 5 'z = 3' >>moved/source.py
commit
check 0 5 5
count_json 5 5 null
# A plain new file still counts in full next to a pure move.
"$git" reset -q --hard "$base"
mkdir moved
"$git" mv source.py moved/source.py
lines 50 'w = 4' >new_file.py
commit
check 0 50 50
count_json 50 50 null
new_repo exemptions
mkdir -p .github vendor third_party testdata fixtures __snapshots__ golden
printf 'local/*\n' >.github/pr-size-exempt.txt
printf 'marked.py linguist-generated\nvendored.py linguist-vendored\n' >.gitattributes
printf '# Code generated; DO NOT EDIT.\n' >generated.py
commit
base=$("$git" rev-parse HEAD)
mkdir local
for path in MODULE.bazel.lock go.sum pnpm-lock.yaml uv.lock Cargo.lock \
  vendor/a.py third_party/a.py testdata/a.py fixtures/a.py __snapshots__/a.py \
  golden/a.py result.golden local/a.py marked.py vendored.py readme.md data.csv; do
  lines 1600 'x = 1' >"$path"
done
lines 1600 'x = 1' >>generated.py
printf '\0binary\n' >binary.py
commit
check 0 0 0
for path in BUILD BUILD.bazel MODULE.bazel tool.bzl; do
  new_repo "$path"
  lines 401 'x = 1' >"$path"
  commit
  check 1 401 401
done
PR_AUTHOR='tbhb-dev-renovate[bot]' check 0 0 0
bootstrap_repo() {
  mkdir "$scratch/$1"
  cd "$scratch/$1"
  "$git" init -q
  "$git" -c user.name=test -c user.email=test@example.invalid commit -qm 'Initial commit' --allow-empty
  base=$("$git" rev-parse HEAD)
}
# The baseline PR is skipped only while main's live tip is its single root
# commit and its base is that commit. The root carries no trailer.
big() {
  lines 401 'x = 1' >source.py
  commit
}
skip() { (
  export MAIN_TIP=${MAIN_TIP-$base}
  "$@"
); }
bootstrap_repo initial_pr
lines 3000 'x = 1' >source.py
commit
skip check 0 0 0
skip count_json 0 0 null
# A missing or mismatched live tip leaves the limit on.
bootstrap_repo no_inputs
big
check 1 401 401
MAIN_TIP=0000000000000000000000000000000000000000 skip check 1 401 401
MAIN_TIP='' skip check 1 401 401
# Once main moves past the root, the tip no longer matches the base.
bootstrap_repo moved
tip=$base
echo first >first.txt
commit
base=$("$git" rev-parse HEAD)
lines 401 'x = 1' >second.py
commit
MAIN_TIP=$tip skip check 1 401 401
# A stale root base never qualifies once main has a newer tip, even though the
# base is still a single root commit.
bootstrap_repo stale_base
root=$base
echo first >first.txt
commit
tip=$("$git" rev-parse HEAD)
base=$root
big
MAIN_TIP=$tip skip check 1 401 401
# A shallow clone can't prove the base is the only commit: here the base is a
# shallow boundary that looks like a root.
bootstrap_repo shallow_base
echo first >first.txt
commit
base=$("$git" rev-parse HEAD)
big
"$git" clone -q --depth 2 "file://$PWD" "$scratch/shallow_clone"
cd "$scratch/shallow_clone"
skip check 1 401 401
# A base that is not the single root commit never qualifies, even when it is
# main's tip.
bootstrap_repo two_commits
echo first >first.txt
commit
base=$("$git" rev-parse HEAD)
big
skip check 1 401 401
# Temporary alpha-growth gate: refuse newly added Python files under alpha on
# ordinary branches while allowing edits, moves, deletes and exempt branches.
alpha_check() {
  local expected=$1 head_branch=$2 expected_path=${3:-} status=0 output
  local repo=$PWD
  output=$(cd "$runfiles" && PR_SIZE_HEAD_BRANCH="$head_branch" PR_SIZE_POLICY_BASE="$base" \
    BUILD_WORKSPACE_DIRECTORY="$repo" "$checker" "$base" HEAD 2>&1) || status=$?
  echo "$output"
  [[ $status == "$expected" ]] || exit 1
  if ((expected)); then
    [[ $output == *'temporary'* && $output == *'alpha package is gone'* ]] || exit 1
    [[ $output == *'tbhbdev/<package>/'* && $output == *'alpha/command_modules.py'* ]] || exit 1
    [[ $output == *"$expected_path"* ]] || exit 1
  fi
}
new_repo alpha_growth
mkdir -p .github factory/cli/src/tbhbdev/alpha
printf 'agent/tbhbdev-cleanup-*\nagent/tbhbdev-split-*\n' >.github/pr-size-exempt-branches.txt
printf 'x = 1\n' >factory/cli/src/tbhbdev/alpha/existing.py
printf 'x = 2\n' >factory/cli/src/tbhbdev/alpha/move_me.py
printf 'x = 3\n' >factory/cli/src/tbhbdev/alpha/delete_me.py
printf 'x = 4\n' >factory/cli/src/tbhbdev/alpha/rename_me.py
commit
base=$("$git" rev-parse HEAD)
# New source file under alpha fails on an ordinary branch and passes on exempt branches.
printf 'y = 1\n' >factory/cli/src/tbhbdev/alpha/new_module.py
commit
alpha_check 1 agent/feature-work factory/cli/src/tbhbdev/alpha/new_module.py
alpha_check 0 agent/tbhbdev-cleanup-move
alpha_check 0 agent/tbhbdev-split-cli
# New test under tests/*/alpha/ and flat tests/test_alpha_*.py also fail on ordinary branches.
"$git" reset -q --hard "$base"
mkdir -p factory/cli/tests/unit/alpha
printf 'def test_new(): pass\n' >factory/cli/tests/unit/alpha/test_new.py
commit
alpha_check 1 agent/feature-work factory/cli/tests/unit/alpha/test_new.py
alpha_check 0 agent/tbhbdev-cleanup-tests
"$git" reset -q --hard "$base"
mkdir -p factory/cli/tests
printf 'def test_flat(): pass\n' >factory/cli/tests/test_alpha_flat.py
commit
alpha_check 1 agent/feature-work factory/cli/tests/test_alpha_flat.py
alpha_check 0 agent/tbhbdev-split-tests
# Editing an existing alpha file passes on an ordinary branch.
"$git" reset -q --hard "$base"
printf 'x = 10\n' >factory/cli/src/tbhbdev/alpha/existing.py
commit
alpha_check 0 agent/feature-work
# Moving a file out of alpha, renaming within alpha, and deleting under alpha pass.
"$git" reset -q --hard "$base"
mkdir -p factory/cli/src/tbhbdev/subject factory/cli/src/tbhbdev/alpha/sub
"$git" mv factory/cli/src/tbhbdev/alpha/move_me.py factory/cli/src/tbhbdev/subject/move_me.py
"$git" mv factory/cli/src/tbhbdev/alpha/rename_me.py factory/cli/src/tbhbdev/alpha/sub/rename_me.py
"$git" rm -q factory/cli/src/tbhbdev/alpha/delete_me.py
commit
alpha_check 0 agent/feature-work
# Flat-test gate: refuse a new test_*.py directly in factory/cli/tests/ on
# ordinary branches; tests/unit/ and deeper paths, edits, moves and deletes pass.
flat_check() {
  local expected=$1 head_branch=$2 expected_path=${3:-} status=0 output
  local repo=$PWD
  output=$(cd "$runfiles" && PR_SIZE_HEAD_BRANCH="$head_branch" PR_SIZE_POLICY_BASE="$base" \
    BUILD_WORKSPACE_DIRECTORY="$repo" "$checker" "$base" HEAD 2>&1) || status=$?
  echo "$output"
  [[ $status == "$expected" ]] || exit 1
  if ((expected)); then
    [[ $output == *'flat test file'* && $output == *'factory/cli/tests/unit/'* ]] || exit 1
    [[ $output == *"$expected_path"* ]] || exit 1
  fi
}
new_repo flat_tests
mkdir -p .github factory/cli/tests/unit
printf 'agent/tbhbdev-cleanup-*\n' >.github/pr-size-exempt-branches.txt
printf 'def test_old(): pass\n' >factory/cli/tests/test_existing.py
printf 'def test_move(): pass\n' >factory/cli/tests/test_move_me.py
printf 'def test_delete(): pass\n' >factory/cli/tests/test_delete_me.py
commit
base=$("$git" rev-parse HEAD)
# A new flat test fails on an ordinary branch and passes on an exempt one.
printf 'def test_new(): pass\n' >factory/cli/tests/test_new.py
commit
flat_check 1 agent/feature-work factory/cli/tests/test_new.py
flat_check 0 agent/tbhbdev-cleanup-tests
# A new test under tests/unit/ or a nested folder passes.
"$git" reset -q --hard "$base"
mkdir -p factory/cli/tests/unit/deep factory/cli/tests/test_dir
printf 'def test_new(): pass\n' >factory/cli/tests/unit/test_new.py
printf 'def test_new(): pass\n' >factory/cli/tests/unit/deep/test_new.py
printf 'def test_new(): pass\n' >factory/cli/tests/test_dir/helper.py
commit
flat_check 0 agent/feature-work
# Editing, moving into tests/unit/ and deleting a flat test pass.
"$git" reset -q --hard "$base"
mkdir -p factory/cli/tests/unit
printf 'def test_old(): assert True\n' >factory/cli/tests/test_existing.py
"$git" mv factory/cli/tests/test_move_me.py factory/cli/tests/unit/test_move_me.py
"$git" rm -q factory/cli/tests/test_delete_me.py
commit
flat_check 0 agent/feature-work
printf 'PASS: both limits, boundaries, free lines, exemptions, Bazel, Renovate, the root-commit baseline, the temporary alpha-growth gate and the flat-test gate\n'
