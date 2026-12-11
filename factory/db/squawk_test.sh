#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Runs Squawk over the db migrations, which must pass, and over a fixture of breaches, which must fail.
# Arguments: the squawk binary, the config, the fixture, then the migrations.

set -euo pipefail

squawk="$TEST_SRCDIR/$1"
config="$2"
fixture="$3"
shift 3

"$squawk" --config "$config" "$@"

if report=$("$squawk" --config "$config" "$fixture" 2>&1); then
  echo "squawk passed the fixture, want a failure" >&2
  exit 1
fi

for rule in prefer-text-field require-concurrent-index-creation; do
  if [[ $report != *"$rule"* ]]; then
    echo "squawk report has no $rule:" >&2
    echo "$report" >&2
    exit 1
  fi
done
