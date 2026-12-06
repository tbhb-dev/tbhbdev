# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Change records of the self-improvement pass: fields, triggers and state rows.

A record is one candidate change. Its `state` moves only along `ROWS`; a pass
opens a record when a trigger fires and withdraws it when the trigger stops.
"""

import json
import re
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from pathlib import Path

FIELDS = ("id", "trigger", "subject", "state", "opened_at", "updated_at", "evidence")
# Trigger name to the count of signals that opens a candidate.
THRESHOLDS = {"repeated-failure": 3, "slow-check": 5, "review-rework": 2}
# The allowed state moves, as (from, to). A new record starts from `None`.
ROWS = frozenset(
    {
        (None, "candidate"),
        ("candidate", "withdrawn"),
        ("withdrawn", "candidate"),
    }
)


class Signal(TypedDict):
    trigger: str
    subject: str
    count: int


class Record(TypedDict):
    id: str
    trigger: str
    subject: str
    state: str
    opened_at: str
    updated_at: str
    evidence: int


def fires(signal: Signal) -> bool:
    """Whether SIGNAL reaches its trigger's threshold.

    Raises:
        ValueError: The trigger is not in `THRESHOLDS`.
    """
    threshold = THRESHOLDS.get(signal["trigger"])
    if threshold is None:
        message = f"unknown trigger {signal['trigger']!r}"
        raise ValueError(message)
    return signal["count"] >= threshold


def record_id(signal: Signal) -> str:
    """The id a signal's record carries: its trigger and a slug of its subject."""
    slug = re.sub(r"[^a-z0-9]+", "-", signal["subject"].lower()).strip("-")
    return f"{signal['trigger']}-{slug}"


def open_candidate(signal: Signal, now: str) -> Record:
    """A new record in state `candidate` for SIGNAL."""
    return {
        "id": record_id(signal),
        "trigger": signal["trigger"],
        "subject": signal["subject"],
        "state": "candidate",
        "opened_at": now,
        "updated_at": now,
        "evidence": signal["count"],
    }


def move(record: Record, state: str, now: str) -> Record:
    """RECORD in STATE as of NOW.

    Raises:
        ValueError: No row of `ROWS` moves the record from its state to STATE.
    """
    if (record["state"], state) not in ROWS:
        message = f"no row {record['state']} -> {state}"
        raise ValueError(message)
    return {**record, "state": state, "updated_at": now}


def save(directory: Path, record: Record) -> None:
    """Write RECORD to `DIRECTORY/<id>.json`."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{record['id']}.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )


def load(directory: Path) -> list[Record]:
    """Every record in DIRECTORY, ordered by file name; none if it is absent."""
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(directory.glob("*.json"))
    ]
