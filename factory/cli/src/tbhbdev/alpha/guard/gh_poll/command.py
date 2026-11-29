# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the GitHub polling and Git hook guards on a harness payload."""

import json
from contextlib import suppress

from tbhbdev.alpha.guard.gh_poll.decision import inspect
from tbhbdev.alpha.guard.git_hooks import verdict
from tbhbdev.guard.payload import Refusal, command_of, decision, tool_of
from tbhbdev.repo.location import read_hook_stdin

GIT_HOOKS_RULE = "git-hooks"


def main() -> int:
    """Read the payload on stdin; print a deny decision for a blocked call."""
    with suppress(Exception):  # fail open on any crash
        data = read_hook_stdin()
        text, antigravity = command_of(data)
        tool = tool_of(data)
        message = inspect(text)[0]
        if not message and (reason := verdict(text)):
            message = Refusal(GIT_HOOKS_RULE, reason)
        if message:
            print(
                json.dumps(
                    decision(
                        message, rule=message.rule, tool=tool, antigravity=antigravity
                    )
                )
            )
    return 0
