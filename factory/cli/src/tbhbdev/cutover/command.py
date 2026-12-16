"""Print the read-only cutover comparison by running the Go `report` command."""

import argparse
import os
import shutil
import sys
from pathlib import Path

from tbhbdev.support import process
from tbhbdev.support.base_dirs import load_base_dirs

GO_BINARY = "tbhbdev-next"
TIMEOUT = 300


def find_binary() -> str | None:
    """The Go binary that `tbhbdev install` wrote, else the first on PATH.

    The installer writes it to the agent-bin directory, which only agent
    sessions have on PATH, so an operator's shell needs the direct lookup.
    """
    installed = load_base_dirs().data_home / "tbhbdev" / "agent-bin" / GO_BINARY
    if installed.is_file() and os.access(installed, os.X_OK):
        return str(installed)
    return shutil.which(GO_BINARY)


def main(argv: list[str], prog: str) -> int:
    """Print the comparison of EXTRACT and EVENTS as JSON; write nothing.

    The files are the documented ones: a JSON extract and skeleton `pr_ended`
    events as a JSON array or JSON lines. The Go `report` command decodes and
    compares them, so this command reads exactly what that command reads.
    """
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("extract", type=Path, help="JSON extract")
    parser.add_argument("events", type=Path, help="skeleton pr_ended events")
    args = parser.parse_args(argv)
    binary = find_binary()
    if binary is None:
        sys.stderr.write(f"{prog}: {GO_BINARY} is not installed; run tbhbdev install\n")
        return 2
    done = process.run(
        [binary, "report", str(args.extract), str(args.events)], timeout=TIMEOUT
    )
    sys.stdout.write(done.stdout.decode(errors="replace"))
    sys.stderr.write(done.stderr.decode(errors="replace"))
    if done.returncode is None:
        sys.stderr.write(f"{prog}: {GO_BINARY} report did not finish\n")
        return 2
    return done.returncode
