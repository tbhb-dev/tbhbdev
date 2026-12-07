#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail
if [[ -n ${GIT_RLOCATIONPATH:-} ]]; then
  git_tool=${TEST_SRCDIR:?}/${GIT_RLOCATIONPATH}
  export PATH="${git_tool%/*}:$PATH"
fi
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TEMPLATE_DIR=''
exec "${TEST_SRCDIR:?}/${TEST_RLOCATIONPATH:?}"
