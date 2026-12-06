#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Usage: model_check.sh JAVA JAR MODEL MODULES NAME=RESULT...
# MODULES is a space-separated list of files the model opens, or empty. Each
# NAME=RESULT declares what Alloy must report for one command: SAT or UNSAT.
set -euo pipefail

java=$1 jar=$2 model=$3 modules=$4
shift 4

scratch=$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/alloy.XXXXXX")
trap 'rm -rf "$scratch"' EXIT

# Alloy finds the modules a model opens by path, beside it. Copy every input
# into one directory, as real files.
mkdir "$scratch/src"
# Split the space-separated module list into individual files.
# shellcheck disable=SC2086
for file in "$model" $modules; do
  if [[ -e $scratch/src/${file##*/} ]]; then
    echo "alloy_check_test: error: two inputs are named ${file##*/}" >&2
    exit 2
  fi
  cp -L "$file" "$scratch/src/"
done

status=0
(
  cd "$scratch/src"
  env -u JAVA_TOOL_OPTIONS -u _JAVA_OPTIONS -u JDK_JAVA_OPTIONS "$OLDPWD/$java" \
    -Djava.awt.headless=true -jar "$OLDPWD/$jar" \
    exec -f -c '*' -t none -o "$scratch/out" "${model##*/}"
) >"$scratch/alloy.log" 2>&1 || status=$?

if ((status != 0)); then
  echo "alloy_check_test: Alloy exited $status"
  cat "$scratch/alloy.log"
  exit 1
fi

# One line per command: "00. check Name   scope [count]   SAT". The last
# field is the result; a name never has spaces.
found=$(awk '$2 == "check" || $2 == "run" { print $3 "=" $NF }' "$scratch/alloy.log")

failed=0
for want in "$@"; do
  name=${want%%=*}
  reported=$(awk -F= -v name="$name" '$1 == name { print $2 }' <<<"$found")
  if [[ -z $reported ]]; then
    echo "alloy_check_test: the model has no command named $name"
    failed=1
  elif [[ $reported != "${want#*=}" ]]; then
    echo "alloy_check_test: expected $name to be ${want#*=}, but Alloy reported $reported"
    failed=1
  fi
done

# A command the declaration leaves out is never checked, so name it.
while IFS='=' read -r name _; do
  declared=0
  for want in "$@"; do
    [[ ${want%%=*} == "$name" ]] && declared=1
  done
  if ((! declared)); then
    echo "alloy_check_test: the model command $name has no expected result"
    failed=1
  fi
done <<<"$found"

cat "$scratch/alloy.log"
exit "$failed"
