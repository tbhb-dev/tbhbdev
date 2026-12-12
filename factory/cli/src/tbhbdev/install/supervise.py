"""Run a loop pass by pass, so each pass starts on the install that is live."""

import subprocess  # nosec B404
import sys
import time
from pathlib import Path


def run(argv: list[str], interval: float) -> int:
    """Run `tbhbdev ARGV` repeatedly until a pass exits nonzero; return its status.

    A pass finishes on the install it started with. The next pass starts the
    live entry point again, which loads whatever install was switched in, and
    this prints one line whenever that install changed.
    """
    live = Path.home() / ".local/bin/tbhbdev"
    running = live.resolve()
    while True:
        if not running.is_file():
            print(f"supervise: no install at {live}", file=sys.stderr)
            return 1
        status = subprocess.run([live, *argv], check=False).returncode  # nosec B603
        if status:
            return status
        time.sleep(interval)
        if (latest := live.resolve()) != running:
            print(f"supervise: reload {running} -> {latest}", file=sys.stderr)
            running = latest
