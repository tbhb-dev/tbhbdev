#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# The root .bazelrc imports the generated preset, so `--config=ci` sets the
# flags CI relies on. The test reads the rc file the way Bazel does (imports
# in place, then the config's lines) and checks that the effective
# `--config=ci` flags include the preset's. `bazel --announce_rc` prints
# exactly these flags.
#
# BAZELRC_RLOCATIONPATH is the root .bazelrc's runfiles path.
# PRESET_RLOCATIONPATH is the preset's runfiles path.

set -euo pipefail

rc=${TEST_SRCDIR:?}/${BAZELRC_RLOCATIONPATH:?}
preset=${TEST_SRCDIR:?}/${PRESET_RLOCATIONPATH:?}

failures=0

# effective: the root rc file's lines with each import replaced by the
# preset's lines.
effective=$(
  while IFS= read -r line; do
    if [[ $line == 'import %workspace%/lib/rules/preset.bazelrc' ]]; then
      cat "$preset"
    else
      printf '%s\n' "$line"
    fi
  done <"$rc"
)

# expect_ci_flag FLAG: some common, build or test line for the ci config must
# set FLAG.
expect_ci_flag() {
  if ! grep -Eq "^(common|build|test):ci ${1}\$" <<<"$effective"; then
    echo "FAIL: --config=ci does not set $1" >&2
    failures=$((failures + 1))
  fi
}

# expect_flag FLAG: some common line without a config must set FLAG.
expect_flag() {
  if ! grep -Eq "^common ${1}\$" <<<"$effective"; then
    echo "FAIL: the root rc file does not set $1" >&2
    failures=$((failures + 1))
  fi
}

expect_ci_flag '--announce_rc'
expect_ci_flag '--flaky_test_attempts=2'
expect_ci_flag '--remote_download_outputs="?minimal"?'
expect_flag '--nosandbox_default_allow_network'

if ((failures > 0)); then
  exit 1
fi
