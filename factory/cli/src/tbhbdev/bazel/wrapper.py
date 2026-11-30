"""Run the real Bazel and send one summary line when an invocation ends."""

import json
import os
import subprocess  # nosec B404
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.bazel import build_events
from tbhbdev.run_telemetry import records

if TYPE_CHECKING:
    from collections.abc import Sequence

REAL_ENV = "TBHBDEV_BAZEL_REAL"
COMMANDS = frozenset({"build", "test", "run", "coverage", "query"})
_EVENT_FLAG = "--build_event_json_file="


def _command_index(argv: Sequence[str]) -> int | None:
    # Startup options come first and always carry their value after "=".
    return next((i for i, arg in enumerate(argv) if not arg.startswith("-")), None)


def main(argv: Sequence[str], prog: str) -> int:
    real = os.environ.get(REAL_ENV)
    if not real:
        sys.stderr.write(f"{prog}: {REAL_ENV} must name the real Bazel\n")
        return 2
    index = _command_index(argv)
    if index is None or argv[index] not in COMMANDS:
        return subprocess.run([real, *argv], check=False).returncode  # nosec B603

    with tempfile.TemporaryDirectory(prefix="bazel-events-") as directory:
        events = Path(directory) / "events.jsonl"
        command = [
            real,
            *argv[: index + 1],
            f"{_EVENT_FLAG}{events}",
            *argv[index + 1 :],
        ]
        try:
            code = subprocess.run(command, check=False).returncode  # nosec B603
        finally:
            _send(events)
    return code


def _send(events: Path) -> None:
    try:
        with events.open(encoding="utf-8") as lines:
            summary = build_events.summarize(lines)
    except OSError:
        return
    if counts := os.environ.get(build_events.COUNTS_ENV):
        line = json.dumps({key: summary[key] for key in build_events.COUNT_KEYS})
        with suppress(OSError), Path(counts).open("a", encoding="utf-8") as out:
            out.write(line + "\n")
    endpoint, keys = records.from_environment()
    records.send(endpoint, keys, json.dumps({"event": "bazel_invocation", **summary}))
