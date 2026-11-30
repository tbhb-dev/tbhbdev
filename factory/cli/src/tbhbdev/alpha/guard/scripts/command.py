# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the operator script guard on a harness payload."""

import json
import os

from tbhbdev.alpha.guard.scripts.filesystem import first_refusal
from tbhbdev.guard.payload import command_of, decision, tool_of
from tbhbdev.repo.location import read_hook_stdin

HOOK = "guard-scripts"


def main() -> int:
    """Read the payload on stdin; print a deny decision for a refused write."""
    try:
        data = read_hook_stdin()
        message = first_refusal(data, os.environ)
        if message:
            print(
                json.dumps(
                    decision(
                        message,
                        rule=message.rule,
                        tool=tool_of(data),
                        antigravity=command_of(data)[1],
                        hook=HOOK,
                    )
                )
            )
    except Exception:  # noqa: BLE001  # fail open on any crash
        return 0
    return 0
