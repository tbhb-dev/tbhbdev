"""`tbhbdev loops`: walking-skeleton heartbeat loop and systemd supervisor."""

import argparse
import json
import shutil
import signal
import sys
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev import version
from tbhbdev.support import process

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

DEFAULT_INTERVAL_SECONDS = 60.0


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        msg = "must be non-negative"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def _emit(record: Mapping[str, object]) -> None:
    sys.stdout.write(json.dumps(record, separators=(",", ":")) + "\n")
    sys.stdout.flush()


@contextmanager
def _stop_signal() -> Generator[threading.Event]:
    stop = threading.Event()
    previous = {
        sig: signal.signal(sig, lambda _signum, _frame: stop.set())
        for sig in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        yield stop
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _build_identity() -> str:
    try:
        return version.installed_identity(metadata.distribution(version.NAME))
    except metadata.PackageNotFoundError, OSError, ValueError:
        return version.UNKNOWN


def _installed_version(tool: str) -> str | None:
    result = process.run([tool, "--version"], timeout=10)
    if not result.ok:
        return None
    text = result.stdout.decode("utf-8", errors="replace").strip()
    return text or None


def _restart_unit(unit: str) -> int | None:
    result = process.run(["systemctl", "--user", "restart", unit], timeout=30)
    return 0 if result.ok else result.returncode


def run_heartbeat(interval: float) -> int:
    """Run the heartbeat loop, logging one JSON line per pass until stopped."""
    build = _build_identity()
    pass_number = 0
    with _stop_signal() as stop:
        while not stop.is_set():
            pass_number += 1
            _emit(
                {
                    "ts": datetime.now(UTC).isoformat(timespec="seconds"),
                    "loop": "heartbeat",
                    "kind": "pass_ended",
                    "pass": pass_number,
                    "build": build,
                }
            )
            stop.wait(interval)
    return 0


def supervise(unit: str, interval: float) -> int:
    """Restart UNIT when the installed `tbhbdev` tool version changes."""
    tool = shutil.which("tbhbdev") or str(Path.home() / ".local/bin/tbhbdev")
    current = _installed_version(tool)
    with _stop_signal() as stop:
        while not stop.wait(interval):
            latest = _installed_version(tool)
            if latest is None:
                continue
            if current is None:
                current = latest
                continue
            if latest == current:
                continue
            code = _restart_unit(unit)
            if code == 0:
                _emit(
                    {
                        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
                        "loop": "supervisor",
                        "kind": "unit_restarted",
                        "unit": unit,
                        "from": current,
                        "to": latest,
                    }
                )
                current = latest
            else:
                _emit(
                    {
                        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
                        "loop": "supervisor",
                        "kind": "restart_failed",
                        "unit": unit,
                        "from": current,
                        "to": latest,
                        "returncode": code,
                    }
                )
    return 0


def main(argv: list[str], prog: str) -> int:
    """Run a loop or supervise a loop unit."""
    parser = argparse.ArgumentParser(prog=prog, description="Run or supervise loops.")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    run_parser = subparsers.add_parser("run", help="run a loop")
    run_parser.add_argument("loop", choices=["heartbeat"], help="loop name")
    run_parser.add_argument(
        "--interval",
        type=_non_negative_float,
        default=DEFAULT_INTERVAL_SECONDS,
        help="seconds between passes",
    )

    sup_parser = subparsers.add_parser(
        "supervise", help="restart a unit when the installed tool version changes"
    )
    sup_parser.add_argument("unit", help="systemd user unit name")
    sup_parser.add_argument(
        "--interval",
        type=_non_negative_float,
        default=DEFAULT_INTERVAL_SECONDS,
        help="seconds between version checks",
    )

    args = parser.parse_args(argv)
    if args.subcommand == "run":
        return run_heartbeat(args.interval)
    return supervise(args.unit, args.interval)
