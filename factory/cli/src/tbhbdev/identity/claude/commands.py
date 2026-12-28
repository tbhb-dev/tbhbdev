# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Persist pending Claude commands for commit attribution."""

import time
import uuid
lazy from collections.abc import Callable, Collection, Iterator
lazy from pathlib import Path

from tbhbdev.identity import commands as shell_commands
from tbhbdev.identity import storage
from tbhbdev.identity.claude.matching import (
    CMD_WINDOW,
    agent_for_commands,
    rec_hashes,
)
from tbhbdev.identity.records import hx, rec_ts, sha256_64
from tbhbdev.identity.sessions import session_stores
from tbhbdev.identity.storage import (
    locked,
    state_dir,
    user_store,
    write_json,
    write_private_json,
)
lazy from tbhbdev.support.json import JSON


def command_records(store: Path, root: str) -> Iterator[tuple[Path, JSON]]:
    """Pending (not done) command records for a root session in one store."""
    for path in (store / "cmds" / hx(root)).glob("*.json"):
        rec = storage.read_record(path)
        if rec and not rec.get("done"):
            yield path, rec


def record_command(
    root: str, agent: str | None, cmd: object, cwd: Path | None = None
) -> None:
    """Record a Bash command about to run, by hash, with the agent running it."""
    if not isinstance(cmd, str):
        return
    state = state_dir(cwd)
    name = f"{uuid.uuid4().hex}.json"
    rec: JSON = {
        "agent": agent,
        "cmd": shell_commands.cmd_hashes(cmd),
        "ts": time.time(),
        "done": None,
    }
    if state:
        write_json(state / "cmds" / hx(root) / name, rec)
    # A copy in the user's store lets a commit in another clone find the agent,
    # and is the only record of a session whose directory is no repository.
    try:
        user_cmds = user_store() / "cmds" / hx(root)
        # The chmod below sets the mode whatever this one was, so the pragma
        # hides equivalent mutants.
        user_cmds.mkdir(mode=0o700, parents=True, exist_ok=True)  # pragma: no mutate
        user_store().chmod(0o700)
        if state:
            references = user_store() / "cmd-stores" / hx(root)
            references.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_private_json(
                references / f"{hx(sha256_64(str(state)))}.json", {"store": str(state)}
            )
        write_private_json(user_cmds / name, rec)
    except OSError:
        return


type Writer = Callable[[Path, JSON], None]


def writable_stores(cwd: Path | None, *, user_only: bool) -> list[tuple[Path, Writer]]:
    """The stores whose command records a hook updates, each with its writer.

    ``user_only`` leaves the directory's repository alone, as in another
    owner's repository.
    """
    if user_only and not user_store().exists():
        return []
    state = None if user_only else state_dir(cwd)
    stores: list[tuple[Path, Writer]] = [(user_store(), write_private_json)]
    if state:
        stores.insert(0, (state, write_json))
    return stores


def update_newest(
    root: str,
    cmd: object,
    agent: str | None,
    fields: JSON,
    stores: list[tuple[Path, Writer]],
) -> None:
    """Set fields on the newest pending record for (agent, command) in each store.

    A record of a background task is left alone: its command still runs.
    """
    if not isinstance(cmd, str):
        return
    hashes = set(shell_commands.cmd_hashes(cmd))
    for store, write in stores:
        try:
            with locked(store):
                candidates = [
                    (path, rec)
                    for path, rec in command_records(store, root)
                    if rec.get("agent") == agent
                    and hashes & rec_hashes(rec)
                    and not rec.get("task")
                ]
                best = max(candidates, key=lambda item: rec_ts(item[1]), default=None)
                if best:
                    best[1].update(fields)
                    write(*best)
        except OSError:
            continue


def finish_command(
    root: str,
    cmd: object,
    agent: str | None,
    cwd: Path | None = None,
    *,
    user_only: bool = False,
) -> None:
    """Mark the newest pending record for (agent, command) done.

    A later identical command is then unambiguous. ``user_only`` leaves the
    directory's repository alone, as in another owner's repository.
    """
    stores = writable_stores(cwd, user_only=user_only)
    update_newest(root, cmd, agent, {"done": time.time()}, stores)


def recent_commands(
    root: str,
    cwd: Path | None,
    now: float,
    *,
    project: Path | None = None,
    tasks: Collection[str] = (),
) -> list[JSON]:
    """Pending commands for this root that overlap the attribution window.

    The record of a background task in ``tasks`` counts at any age, since
    that task's process is running now.
    """
    return [
        rec
        for store in [*session_stores(root, cwd, project=project), user_store()]
        for _, rec in command_records(store, root)
        if 0 <= now - rec_ts(rec) < CMD_WINDOW or rec.get("task") in tasks
    ]


def match_command_agent(
    root: str,
    command_lines: list[str],
    cwd: Path | None = None,
    *,
    project: Path | None = None,
    tasks: Collection[str] = (),
) -> str | None:
    """Match ancestry to a recorded agent, refusing an unresolved active child."""
    records = recent_commands(root, cwd, time.time(), project=project, tasks=tasks)
    return agent_for_commands(records, command_lines, tasks)
