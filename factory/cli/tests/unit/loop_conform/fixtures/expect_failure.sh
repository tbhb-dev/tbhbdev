#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Runs a loop_conform_test target's script and passes only when it fails.
if "$1"; then
  echo "expected $1 to fail" >&2
  exit 1
fi
