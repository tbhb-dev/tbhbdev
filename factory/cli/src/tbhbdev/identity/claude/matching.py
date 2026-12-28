# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Match pending Claude commands against process command lines."""

from typing import cast
lazy from collections.abc import Collection

from tbhbdev.identity import commands as shell_commands
from tbhbdev.identity.records import AttributionError, as_str
lazy from tbhbdev.support.json import JSON

CMD_WINDOW = 2 * 3600


def rec_hashes(rec: JSON) -> set[str]:
    """A stored command record's command hashes (our own store: trusted)."""
    hashes = rec.get("cmd", [])
    return set(cast("list[str]", hashes))  # pragma: no mutate -- a runtime no-op


def agent_for_commands(
    records: list[JSON], command_lines: list[str], tasks: Collection[str] = ()
) -> str | None:
    """Match pending command records to the process command lines.

    A record matches by its command's hash, or by its background task, whose
    output file the command that claude started writes to.
    """
    hashes = {
        h
        for line in command_lines
        for cand in shell_commands.command_candidates(line)
        for h in shell_commands.cmd_hashes(cand)
    }
    agents = {
        as_str(rec.get("agent"))
        for rec in records
        if hashes & rec_hashes(rec) or rec.get("task") in tasks
    }
    if len(agents) == 1:
        return agents.pop()
    if any(as_str(rec.get("agent")) for rec in records):
        message = (
            "Attribution couldn't be resolved for a commit made while a subagent "
            "was active. Retry the commit from the main session after the "
            "subagent's command finishes."
        )
        raise AttributionError(message)
    return None
