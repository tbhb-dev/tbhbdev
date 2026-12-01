#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail
exec "${TEST_SRCDIR:?}/${TEST_RLOCATIONPATH:?}"
