"""Parse a command's arguments, turning argparse's exit into an exit code."""

from typing import TYPE_CHECKING

from tbhbdev.support.exit_codes import EXIT_ERROR

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence


def parse(
    parser: argparse.ArgumentParser, argv: Sequence[str]
) -> argparse.Namespace | int:
    """Parse `argv`, or return the exit code argparse chose.

    A usage error returns 2 and `--help` returns 0, as argparse exits. An exit with a
    message instead of a status returns 2.
    """
    try:
        return parser.parse_args(argv)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else EXIT_ERROR
