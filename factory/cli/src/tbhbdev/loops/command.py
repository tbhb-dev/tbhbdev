"""`tbhbdev loops`: `run heartbeat` and `supervise UNIT`.

Both commands run until SIGTERM or SIGINT, finish the pass in hand, and exit 0.
Each pass writes one JSON line to standard output.
"""

import argparse
import re
import signal
import sys
import threading

from tbhbdev.loops import heartbeat, supervise
from tbhbdev.support import process

DEFAULT_INTERVAL = 60.0
UNIT = re.compile(r"[A-Za-z0-9@:_.-]+")


def _unit(text: str) -> str:
    if text.startswith("-") or not UNIT.fullmatch(text):
        message = f"not a unit name: {text!r}"
        raise argparse.ArgumentTypeError(message)
    return text


def _interval(text: str) -> float:
    seconds = float(text)
    if seconds <= 0:
        message = "must be greater than 0"
        raise argparse.ArgumentTypeError(message)
    return seconds


def build_parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog)
    verbs = parser.add_subparsers(dest="verb", required=True)
    run = verbs.add_parser("run", help="run one loop")
    loops = run.add_subparsers(dest="loop", required=True)
    beat = loops.add_parser("heartbeat", help="log one line per pass")
    watch = verbs.add_parser("supervise", help="restart a unit on a version change")
    watch.add_argument("unit", type=_unit)
    for each in (beat, watch):
        each.add_argument("--interval", type=_interval, default=DEFAULT_INTERVAL)
    return parser


def _execute(argv: list[str], timeout: float) -> process.Result:
    return process.run(argv, timeout=timeout)


def _emit(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def main(argv: list[str], prog: str) -> int:
    args = build_parser(prog).parse_args(argv)
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda _number, _frame: stop.set())
    if args.verb == "supervise":
        supervise.run(args.unit, args.interval, stop.wait, _execute, _emit)
    else:
        heartbeat.run(args.interval, stop.wait, _emit)
    return 0
