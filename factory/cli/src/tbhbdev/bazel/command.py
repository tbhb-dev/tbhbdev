"""Print a one-line summary of a Bazel build event file."""

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.bazel import build_events

if TYPE_CHECKING:
    from collections.abc import Sequence


def main(argv: Sequence[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)

    with args.path.open(encoding="utf-8") as events:
        summary = build_events.summarize(events)

    print(json.dumps(summary, separators=(",", ":")))
    return 0
