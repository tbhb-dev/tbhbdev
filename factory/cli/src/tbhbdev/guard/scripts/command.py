# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the operator script guard on a harness payload."""

import os

from tbhbdev.guard.payload import command_of, deny, tool_of
from tbhbdev.guard.scripts.filesystem import first_refusal
from tbhbdev.run_telemetry.refusals import send_refusal
from tbhbdev.support.hook_input import read_hook_stdin

HOOK = "guard-scripts"


def main() -> int:
    """Read the payload on stdin; print a deny decision for a refused write."""
    try:
        data = read_hook_stdin()
        message = first_refusal(data, os.environ)
        if message:
            send_refusal(message.rule, tool_of(data), HOOK)
            print(deny(message, antigravity=command_of(data)[1]))
    except Exception:  # noqa: BLE001  # fail open on any crash
        return 0
    return 0
