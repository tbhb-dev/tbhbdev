#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Exits 0 when the run JSON (`gh run view --json jobs`) has failed jobs and every
# failed step in them is "Attest the pushed digest".
#
# Usage: attest-only-failed.sh < run.json

set -euo pipefail

jq -e '
  [.jobs[] | select(.conclusion == "failure")] as $failed
  | ($failed | length) > 0
    and all($failed[];
      [.steps[] | select(.conclusion == "failure") | .name] as $steps
      | ($steps | length) > 0 and all($steps[]; . == "Attest the pushed digest"))
' >/dev/null
