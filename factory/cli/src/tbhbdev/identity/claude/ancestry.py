# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Read the process ancestry of a Claude command."""

import os
from pathlib import Path, PurePath

from tbhbdev.identity.process import fd_path, process_row

ANCESTRY_LIMIT = 16
# Claude Code points a Bash command's stdout and stderr at its task's file.
TASK_FDS = (1, 2)


def is_claude(cmd: str) -> bool:
    """Whether a command line is the claude process itself."""
    return Path(cmd.partition(" ")[0]).name == "claude"


def chain() -> list[tuple[str, str]]:
    """(PID, command line) from this process up to and including claude."""
    out: list[tuple[str, str]] = []
    current = str(os.getpid())
    for _ in range(ANCESTRY_LIMIT):
        row = process_row(current)
        if row is None:
            break
        ppid, cmd = row
        out.append((current, cmd))
        if is_claude(cmd) or ppid in {"", "0", "1"}:
            break
        current = ppid
    return out


def ancestry() -> list[str]:
    """Command lines from this process up to and including the claude process."""
    return [cmd for _, cmd in chain()]


def task_ids() -> list[str]:
    """Task IDs of the Bash command that claude started, from its output files.

    The file is ``tasks/<task ID>.output``. An ``exec`` in the command keeps
    it open, though it replaces the shell whose command line held the text.
    """
    rows = chain()
    started = rows[-2:-1] if rows and is_claude(rows[-1][1]) else []
    paths = {
        PurePath(p) for pid, _ in started for fd in TASK_FDS if (p := fd_path(pid, fd))
    }
    return sorted(
        p.stem for p in paths if p.suffix == ".output" and p.parent.name == "tasks"
    )
