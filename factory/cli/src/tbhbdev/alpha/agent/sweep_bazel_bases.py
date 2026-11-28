"""Decide and prune unowned Bazel output bases that are idle and old enough."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from tbhbdev.alpha.agent import bazel_servers, process_group
from tbhbdev.alpha.agent.run_host import bazel_cache

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

_SECONDS_PER_DAY = 86400


@dataclass(frozen=True)
class IdleContext:
    home: Path
    servers: Mapping[Path, object]
    commands: Sequence[str]
    min_age_days: int
    dry_run: bool
    say: Callable[[str, str], None]
    err: Callable[[str, object], None]


def _read_pid(base: Path) -> int | None:
    try:
        pid = int(bazel_servers.pid_text(base))
    except FileNotFoundError:
        return None
    except OSError, UnicodeError, ValueError:
        return 0
    return max(0, pid)


def pid_keep_reason(base: Path) -> str | None:
    """Return a keep reason for BASE's PID file, or None when no server holds it."""
    pid = _read_pid(base)
    if pid is None:
        return None
    if pid == 0:
        return "unreadable pid file"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return "server alive"
    except OverflowError:
        return "unreadable pid file"
    return "server alive" if process_group.leader_start(pid) is not None else None


def keep_reason(
    base: Path,
    res: Path,
    status: os.stat_result,
    ctx: IdleContext,
    now: float,
) -> str | None:
    """Return why an idle output base must stay, or None when it may be removed."""
    if (reason := pid_keep_reason(base)) is not None:
        return reason
    if res in ctx.servers or bazel_servers.names_output_base(ctx.commands, base):
        return "output base in use"
    if now - status.st_mtime < ctx.min_age_days * _SECONDS_PER_DAY:
        return f"younger than {ctx.min_age_days}d"
    return None


def prune(
    outputs: Sequence[tuple[Path, os.stat_result]],
    prot: set[Path],
    handled: set[Path],
    ctx: IdleContext,
) -> int:
    """Prune unowned idle Bazel output bases and return the count removed."""
    now = time.time()
    removed = 0
    for base, status in outputs:
        if (res := base.resolve()) in handled:
            continue
        if res in prot:
            ctx.say("keep bazel output", f"{base} (live run)")
            continue
        if (reason := keep_reason(base, res, status, ctx, now)) is not None:
            ctx.say("keep bazel output", f"{base} ({reason})")
            continue
        try:
            if ctx.dry_run or bazel_cache.remove_unused_base(ctx.home, base):
                ctx.say("remove bazel output", f"{base} (idle)")
                removed += 1
        except OSError as exc:
            ctx.err(f"remove bazel output {base}", exc)
    return removed
