# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""`tbhbdev factory loop self-improve`: one pass that opens candidates.

A pass reads the signals file, opens a `candidate` record for each trigger that
fires, withdraws a candidate whose trigger stopped, and sends one Loki event per
state move. The event goes out before the record is written, so a failed send
leaves the record unwritten and the next pass retries the move.

Exit status: 0 when the pass ends cleanly, 1 when `--check` finds a pending move,
2 when an input is unreadable or an outside call fails, 64 on a usage error.
"""

import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
lazy import argparse

import httpx2

from tbhbdev.gh_app import args as gh_app_args
from tbhbdev.self_improve import records

if TYPE_CHECKING:
    from collections.abc import Sequence

USAGE = (
    "usage: {prog} loop self-improve [--once] [--check] [--dry-run]"
    " [--signals FILE] [--records DIR]\n"
)
EXIT_PENDING = 1
EXIT_UNREADABLE = 2
EXIT_USAGE = 64
LOKI_URL_ENV = "TBHBDEV_LOKI_URL"
TIMEOUT = httpx2.Timeout(10.0, connect=5.0)
DEFAULT_SIGNALS = "self-improve-signals.json"
DEFAULT_RECORDS = "self-improve-records"

type Move = tuple[str, records.Record]


def now() -> str:
    """The current time as an ISO 8601 UTC stamp."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def send(url: str, line: dict[str, str]) -> None:
    """Send LINE to the Loki at URL as one entry of the `self-improve` stream."""
    response = httpx2.post(
        f"{url}/loki/api/v1/push",
        json={
            "streams": [
                {
                    "stream": {"job": "self-improve"},
                    "values": [[str(time.time_ns()), json.dumps(line)]],
                }
            ]
        },
        timeout=TIMEOUT,
    )
    response.raise_for_status()


def plan(
    existing: Sequence[records.Record], signals: Sequence[records.Signal], stamp: str
) -> list[Move]:
    """The state moves a pass makes: each as the prior state and the new record."""
    by_id = {record["id"]: record for record in existing}
    firing = {records.record_id(s): s for s in signals if records.fires(s)}
    moves: list[Move] = []
    for key, signal in firing.items():
        record = by_id.get(key)
        if record is None:
            moves.append(("none", records.open_candidate(signal, stamp)))
        elif record["state"] == "withdrawn":
            reopened = records.move(record, "candidate", stamp)
            reopened["evidence"] = signal["count"]
            moves.append(("withdrawn", reopened))
    moves.extend(
        ("candidate", records.move(record, "withdrawn", stamp))
        for key, record in by_id.items()
        if record["state"] == "candidate" and key not in firing
    )
    return moves


def parse(argv: Sequence[str]) -> argparse.Namespace:
    """Parse `loop self-improve` flags.

    Raises:
        gh_app_args.UsageError: ARGV is not `loop self-improve [flags]`.
    """
    if list(argv[:2]) != ["loop", "self-improve"]:
        message = "expected `loop self-improve`"
        raise gh_app_args.UsageError(message)
    parser = gh_app_args.Parser(add_help=False)
    # One pass is all there is; the flag lets a scheduler say so.
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--signals", default=DEFAULT_SIGNALS)
    parser.add_argument("--records", default=DEFAULT_RECORDS)
    return parser.parse_args(argv[2:])


def main(argv: Sequence[str], prog: str = "tbhbdev factory") -> int:
    """Run one pass; print each state move as `ID FROM -> TO`."""
    try:
        ns = parse(argv)
    except gh_app_args.UsageError as error:
        sys.stderr.write(f"{prog}: {error}\n{USAGE.format(prog=prog)}")
        return EXIT_USAGE
    writes = not (ns.check or ns.dry_run)
    url = os.environ.get(LOKI_URL_ENV)
    if writes and not url:
        sys.stderr.write(f"{prog}: {LOKI_URL_ENV} is not set\n")
        return EXIT_UNREADABLE
    directory = Path(ns.records)
    try:
        signals = json.loads(Path(ns.signals).read_text(encoding="utf-8"))
        moves = plan(records.load(directory), signals, now())
    except (OSError, ValueError, KeyError) as error:
        sys.stderr.write(f"{prog}: cannot read input: {error!r}\n")
        return EXIT_UNREADABLE
    for before, record in moves:
        if writes and url:
            line = {
                "id": record["id"],
                "trigger": record["trigger"],
                "subject": record["subject"],
                "from": before,
                "to": record["state"],
            }
            try:
                send(url, line)
            except (OSError, httpx2.HTTPError) as error:
                sys.stderr.write(f"{prog}: Loki event failed: {error!r}\n")
                return EXIT_UNREADABLE
            records.save(directory, record)
        sys.stdout.write(f"{record['id']} {before} -> {record['state']}\n")
    return EXIT_PENDING if ns.check and moves else 0
