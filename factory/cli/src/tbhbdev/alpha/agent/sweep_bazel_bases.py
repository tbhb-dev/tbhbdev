"""Decide whether an unowned Bazel output base is idle and old enough to prune."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from tbhbdev.alpha.agent import bazel_servers, process_group

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

_SECONDS_PER_DAY = 86400


@dataclass(frozen=True)
class IdlePolicy:
    servers: Mapping[Path, object]
    commands: Sequence[str]
    min_age_days: int
    now: float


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
    policy: IdlePolicy,
) -> str | None:
    """Return why an idle output base must stay, or None when it may be removed."""
    if (reason := pid_keep_reason(base)) is not None:
        return reason
    if res in policy.servers or bazel_servers.names_output_base(policy.commands, base):
        return "output base in use"
    if policy.now - status.st_mtime < policy.min_age_days * _SECONDS_PER_DAY:
        return f"younger than {policy.min_age_days}d"
    return None
