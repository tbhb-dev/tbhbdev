"""Run a loop pass by pass, so each pass starts on the install that is live."""

import subprocess  # nosec B404
import sys
from pathlib import Path

from tenacity import Retrying, retry_if_result, wait_fixed


def run(argv: list[str], interval: float) -> int:
    """Run `tbhbdev ARGV` repeatedly until a pass exits nonzero; return its status.

    A pass finishes on the install it started with. The next pass starts the
    live entry point again, which loads whatever install was switched in, and
    this prints one line whenever that install changed.
    """
    live = Path.home() / ".local/bin/tbhbdev"
    running: Path | None = None

    def run_pass() -> int:
        nonlocal running
        latest = live.resolve()
        if running is not None and latest != running:
            print(f"supervise: reload {running} -> {latest}", file=sys.stderr)
        running = latest
        if not latest.is_file():
            print(f"supervise: no install at {live}", file=sys.stderr)
            return 1
        return subprocess.run([live, *argv], check=False).returncode  # nosec B603

    return Retrying(
        retry=retry_if_result(lambda status: status == 0),
        wait=wait_fixed(interval),
    )(run_pass)
