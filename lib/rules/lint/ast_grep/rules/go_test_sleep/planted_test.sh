#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

status=0
output=$("$TEST_SRCDIR/$SCAN_RLOCATIONPATH" 2>&1) || status=$?
printf '%s\n' "$output"
[[ $status == 1 ]]
[[ $output == *'sleep_test.go:13:2: error[go-testing-024]'* ]]
[[ $output == *'sleep_test.go:20:'*'error[go-testing-024-reason]'* ]]
[[ $output == *'sleep_test.go:25:3: error[go-testing-024]'* ]]
[[ $output == *'sleep_test.go:31:26: error[no-suppress-all]'* ]]
error_count=$(grep -c 'error\[' <<<"$output")
[[ $error_count == 4 ]]
