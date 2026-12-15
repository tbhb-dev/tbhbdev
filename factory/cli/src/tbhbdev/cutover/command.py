"""Print the read-only cutover comparison of loop and workflow evidence."""

import argparse
import json
import sys
from pathlib import Path

from tbhbdev.cutover import compare, evidence


def main(argv: list[str], prog: str) -> int:
    """Print the comparison of the extracts in FILES as JSON; write nothing."""
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("files", nargs="+", type=Path, help="JSON-lines extracts")
    args = parser.parse_args(argv)
    try:
        loaded = evidence.load(args.files)
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"{prog}: {exc}\n")
        return 2
    sys.stdout.write(
        json.dumps(compare.report(loaded), indent=2, sort_keys=True) + "\n"
    )
    return 0
