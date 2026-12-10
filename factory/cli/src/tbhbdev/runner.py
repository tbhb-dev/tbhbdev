"""The main of a tool whose subcommands are argparse subparsers.

Each subparser sets `run` to its handler. A usage error exits 2, as argparse
does; the tool's own error prints as `PROG: message` and exits 1.
"""

import sys
from typing import TYPE_CHECKING

from tbhbdev.support import arguments

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable


def main(
    parser: argparse.ArgumentParser,
    argv: list[str],
    errors: type[Exception],
) -> int:
    args = arguments.parse(parser, argv)
    if isinstance(args, int):
        return args
    handler: Callable[[argparse.Namespace], int] = args.run
    try:
        return handler(args)
    except errors as exc:
        print(f"{parser.prog}: {exc}", file=sys.stderr)
        return 1
