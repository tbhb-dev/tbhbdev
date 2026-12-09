#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

status=0
output=$("$TEST_SRCDIR/$SCAN_RLOCATIONPATH" 2>&1) || status=$?
printf '%s\n' "$output"
[[ $status == 1 ]]
for hit in \
  'planted.py:10:24: error[efficiency-001-py]' \
  'planted.py:11:9: error[efficiency-003-py]' \
  'planted.py:12:13: error[efficiency-005-py]' \
  'planted.py:13:16: error[efficiency-005-py]' \
  'planted.go:13:7: error[efficiency-001-go]' \
  'planted.go:14:3: error[efficiency-003-go]'; do
  [[ $output == *"$hit"* ]]
done
error_count=$(grep -c 'error\[' <<<"$output")
[[ $error_count == 6 ]]
