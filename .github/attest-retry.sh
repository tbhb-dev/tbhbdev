#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Runs the attest command up to 3 times. It retries only when the output shows
# a transparency-log 5xx, waiting ATTEST_BACKOFF seconds (default 10) times the
# attempt number; any other failure ends the run at once.
#
# Usage: attest-retry.sh COMMAND [ARGS...]

set -euo pipefail

log="$(mktemp)"
trap 'rm -f "$log"' EXIT
for attempt in 1 2 3; do
  if "$@" 2>&1 | tee "$log"; then
    exit 0
  fi
  if ((attempt == 3)) || ! grep -Eq '\(5[0-9]{2}\).*transparency log' "$log"; then
    exit 1
  fi
  echo "::warning::Transparency log 5xx on attempt $attempt; retrying."
  sleep "$((attempt * ${ATTEST_BACKOFF:-10}))"
done
