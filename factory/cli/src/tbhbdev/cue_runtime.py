"""Locate the cue the checkout pins in mise.toml.

The content kernel runs cue only from the path `resolve` returns: the pinned
version, installed by mise when it is absent. The pin lives in mise.toml and
nowhere else.
"""

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.pinned_tools import resolve as pinned_resolve
from tbhbdev.repo.location import git

if TYPE_CHECKING:
    from collections.abc import Sequence


class CueError(RuntimeError):
    """The pinned cue is missing or could not be installed."""


def resolve() -> Path:
    """Return the cue pinned by the current checkout, installing it if absent."""
    code, out = git("rev-parse", "--show-toplevel")
    top = Path(out) if code == 0 else Path.cwd()
    try:
        return Path(pinned_resolve.resolve("cue", top))
    except SystemExit as exc:
        raise CueError(str(exc)) from exc


def main(argv: Sequence[str], prog: str) -> int:
    """`tbhbdev cue path`."""
    if list(argv) != ["path"]:
        sys.stderr.write(f"usage: {prog} path\n")
        return 2
    try:
        path = resolve()
    except CueError as exc:
        sys.stderr.write(f"{prog}: {exc}\n")
        return 1
    sys.stdout.write(f"{path}\n")
    return 0
