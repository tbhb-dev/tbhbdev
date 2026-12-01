"""Locate the cue the checkout pins in mise.toml.

The content kernel runs cue only from the path `resolve` returns: the pinned
version, installed by mise when it is absent. The pin lives in mise.toml and
nowhere else.
"""

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.pinned_tools import resolve as pinned_resolve

if TYPE_CHECKING:
    from collections.abc import Sequence


class CueError(RuntimeError):
    """The pinned cue is missing or could not be installed."""


def resolve(root: Path | None = None) -> Path:
    """Return the cue pinned by a checkout, installing it if absent.

    Without a root, look for mise.toml from the current directory up.
    """
    top = root
    if top is None:
        here = Path.cwd()
        top = next(
            (p for p in (here, *here.parents) if (p / "mise.toml").is_file()), here
        )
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
