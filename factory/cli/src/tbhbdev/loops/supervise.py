"""The supervisor: restart a systemd unit when the installed tool version changes."""

import json
from typing import TYPE_CHECKING

from tbhbdev.support.timestamps import utc_offset_now

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.support.process import Result

READ_TIMEOUT = 30
RESTART_TIMEOUT = 60


def installed_version(execute: Callable[[list[str], float], Result]) -> str | None:
    """What `tbhbdev --version` prints, or None when it can't be read."""
    done = execute(["tbhbdev", "--version"], READ_TIMEOUT)
    text = done.stdout.decode(errors="replace").strip()
    return text if done.ok and text else None


def _check(
    unit: str, seen: str | None, execute: Callable[[list[str], float], Result]
) -> tuple[str, str | None]:
    """One pass: the action taken and the version now seen as the baseline."""
    current = installed_version(execute)
    if current is None:
        return "unreadable", seen
    if seen is None or current == seen:
        return "none", current
    done = execute(["systemctl", "restart", unit], RESTART_TIMEOUT)
    return ("restarted", current) if done.ok else ("restart-failed", seen)


def run(
    unit: str,
    interval: float,
    wait: Callable[[float], bool],
    execute: Callable[[list[str], float], Result],
    emit: Callable[[str], None],
) -> None:
    """Each pass, restart UNIT if the installed version differs from the last seen.

    The first readable version is the baseline. A failed restart keeps the old
    baseline, so the next pass tries again. WAIT returns True once a stop has
    been asked for.
    """
    seen: str | None = None
    while True:
        action, seen = _check(unit, seen, execute)
        record = {"loop": "supervise", "unit": unit, "action": action}
        emit(json.dumps({**record, "version": seen, "at": utc_offset_now()}))
        if wait(interval):
            return
