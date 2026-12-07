#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail
"${TEST_SRCDIR:?}/${TEST_RLOCATIONPATH:?}"
git_tool=${TEST_SRCDIR:?}/${GIT_RLOCATIONPATH:?}
export PATH="${git_tool%/*}:$PATH"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TEMPLATE_DIR=''
exec "${TEST_SRCDIR:?}/${HISTORY_TEST_RLOCATIONPATH:?}"
