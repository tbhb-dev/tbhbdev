# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the GitHub polling, Git hook and review run guards on a harness payload."""

from contextlib import suppress

from tbhbdev.guard import review_commands
from tbhbdev.guard.gh_poll.decision import inspect
from tbhbdev.guard.git_hooks import verdict
from tbhbdev.guard.payload import command_of, deny, tool_of
from tbhbdev.run_telemetry.refusals import send_refusal
from tbhbdev.support.hook_input import read_hook_stdin

HOOK = "guard-gh-poll"


def main() -> int:
    """Read the payload on stdin; print a deny decision for a blocked call."""
    with suppress(Exception):  # fail open on any crash
        data = read_hook_stdin()
        text, antigravity = command_of(data)
        tool = tool_of(data)
        message = review_commands.verdict(text) or inspect(text)[0] or verdict(text)
        if message:
            send_refusal(message.rule, tool, HOOK)
            print(deny(message, antigravity=antigravity))
    return 0
