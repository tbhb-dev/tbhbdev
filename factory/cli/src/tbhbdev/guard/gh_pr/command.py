# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the pull request guard for a harness hook payload."""

import os

from tbhbdev.guard.gh_pr.decision import approval_message, repository_message
from tbhbdev.guard.payload import command_of, deny
from tbhbdev.run_telemetry.refusals import send_refusal
from tbhbdev.support.git import in_tbhb_dev
from tbhbdev.support.hook_input import hook_cwd, read_hook_stdin

HOOK = "guard-gh-pr"
RUN_ENV = "TBHBDEV_AGENT_RUN"  # Set in every agent run's environment.


def main() -> int:
    """Read the payload on stdin; print a deny decision for a blocked call."""
    try:
        data = read_hook_stdin()
        text, antigravity = command_of(data)
        try:
            message = approval_message(text)
        except Exception:  # noqa: BLE001 -- still run the repository guard
            message = None
        if not message:
            message = repository_message(
                text,
                in_repository=bool(os.environ.get(RUN_ENV))
                or in_tbhb_dev(hook_cwd(data)),
            )
        if message:
            send_refusal(message.rule, "Bash", HOOK)
            print(deny(message, antigravity=antigravity))
    except Exception:  # noqa: BLE001  # fail open on any crash
        return 0
    return 0
