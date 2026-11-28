# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Select the Bazel test targets affected by the event's change."""

import os
import sys
import tempfile
from pathlib import Path

from affected_targets import decide, edge

try:
    env, cwd = os.environ, Path.cwd()
    out = Path(tempfile.mkdtemp(prefix="affected-targets.", dir=env["RUNNER_TEMP"]))
    result = edge.git("rev-parse", "HEAD", cwd=cwd, env=env)
    if result.returncode:
        raise edge.FatalError("no Git checkout, so the event's head can't be verified")
    if "\n" in env.get("BAZEL_OPTS", ""):
        raise edge.FatalError("bazel-opts must be one line")
    head = os.fsdecode(result.stdout).rstrip("\n")
    want = env.get("HEAD_SHA", "")
    target_file = out / "targets.txt"
    event, query = env.get("EVENT", ""), env.get("QUERY", "")
    if reason := decide.initial_reason(event, head, want, query):
        mode, ran = "all", False
    else:
        mode, reason, ran = edge.select(cwd, env, target_file, head, sys.stderr)
    streams = {"stdout": sys.stdout, "stderr": sys.stderr}
    edge.finish(
        mode, reason, want or head, target_file, ran=ran, cwd=cwd, env=env, **streams
    )

except edge.FatalError as error:
    sys.stderr.write(f"affected-targets: {error}; stopping\n")
    raise SystemExit(1) from None
