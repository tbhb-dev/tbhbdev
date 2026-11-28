# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Read the facts a finished run leaves: its name, its status line, its limit."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FALLBACK_WAIT = 5 * 60 * 60
_NAME = re.compile(r"[\w.-]+")
_LOOP = re.compile(r"(?P<repo>[\w.-]+?)-(?P<pr>\d+)-loop-r\d+-[0-9a-f]{4}")
_TIED = re.compile(r"[a-z0-9-]+-\d+-")
_WEEKLY_LIMIT = re.compile(r"hit your weekly limit", re.IGNORECASE)
_RESET = re.compile(
    r"resets (?:(?P<mon>[A-Z][a-z]{2}) (?P<day>\d{1,2}), )?"
    r"(?P<hour>\d{1,2})(?::(?P<min>\d{2}))?(?P<half>am|pm) \((?P<zone>[^)]+)\)"
)


@dataclass(frozen=True)
class RunName:
    repo: str | None
    pr: int | None
    tied: bool


@dataclass(frozen=True)
class Status:
    phase: str | None
    rc: str | None

    @property
    def ended(self) -> bool:
        return self.phase == "ended"


def read_run_name(name: str) -> RunName:
    """The repository and pull request a loop run's name carries, if any."""
    if _NAME.fullmatch(name) is None:
        msg = f"invalid run name: {name!r}"
        raise ValueError(msg)
    loop = _LOOP.fullmatch(name)
    repo, pr = (loop["repo"], int(loop["pr"])) if loop else (None, None)
    return RunName(repo, pr, _TIED.match(name) is not None)


def read_status(line: str) -> Status:
    """The phase and exit code of a run's `phase=… rc=…` status line."""
    fields = dict(word.split("=", 1) for word in line.split() if "=" in word)
    return Status(fields.get("phase"), fields.get("rc"))


def limit_message(harness: str, text: str) -> str | None:
    """The limit group a harness's output reports as hit, or None."""
    if harness == "claude" and _WEEKLY_LIMIT.search(text):
        return "sonnet"
    return None


def limit_until(text: str, now: float) -> float:
    """When a limit notice says the limit resets, or five hours on if unclear."""
    found = _RESET.search(text)
    if found is None:
        return now + FALLBACK_WAIT
    try:
        zone = ZoneInfo(found["zone"])
        local = datetime.fromtimestamp(now, zone)
        hour = int(found["hour"]) % 12 + (12 if found["half"] == "pm" else 0)
        clock = {"hour": hour, "minute": int(found["min"] or 0), "second": 0}
        reset = local.replace(microsecond=0, **clock)
        if found["mon"]:
            month = list(calendar.month_abbr).index(found["mon"])
            reset = reset.replace(month=month, day=int(found["day"]))
            if reset.timestamp() <= now:
                reset = reset.replace(year=reset.year + 1)
        elif reset.timestamp() <= now:
            reset += timedelta(days=1)
    except ZoneInfoNotFoundError, ValueError:
        return now + FALLBACK_WAIT
    return reset.timestamp()
