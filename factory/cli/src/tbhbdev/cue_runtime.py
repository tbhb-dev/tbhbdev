"""Locate the cue the checkout pins in mise.toml.

The content kernel runs cue only from the path `resolve` returns: the pinned
version, installed by mise when it is absent, else the cue on PATH. The pin
lives in mise.toml and nowhere else.
"""

import os
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.support import resolve as pinned_resolve
from tbhbdev.support.base_dirs import load_base_dirs

if TYPE_CHECKING:
    from collections.abc import Sequence


class CUEError(RuntimeError):
    """The pinned cue is missing or could not be installed."""


def _own_root() -> Path:
    """The repo root holding this module, or the module's folder outside a repo."""
    here = Path(__file__).resolve().parent
    return next((p for p in (here, *here.parents) if (p / "mise.toml").is_file()), here)


def _installed_mise_cue() -> Path | None:
    """Return an installed cue binary from mise's install store, if present."""
    configured = os.environ.get("MISE_DATA_DIR")
    mise_root = (
        Path(configured).absolute()
        if configured
        else (load_base_dirs().data_home / "mise").absolute()
    )
    installs = mise_root / "installs" / "cue"
    if not installs.is_dir():
        return None
    for entry in sorted(installs.iterdir(), key=lambda p: p.name, reverse=True):
        if entry.is_dir() and (
            executable := pinned_resolve.installed_executable(
                mise_root, "cue", entry.name, "cue"
            )
        ):
            return Path(executable)
    return None


def resolve(root: Path | None = None) -> Path:
    """Return the cue pinned by a checkout, installing it if absent.

    Without a root, resolve from the repo root of this module, so the answer
    does not depend on the current directory. When the pinned cue cannot be
    installed, fall back to an installed mise cue or cue on PATH.
    """
    try:
        return Path(pinned_resolve.resolve("cue", root or _own_root()))
    except SystemExit as exc:
        if installed := _installed_mise_cue():
            return installed
        if on_path := shutil.which("cue"):
            return Path(on_path).absolute()
        raise CUEError(str(exc)) from exc


def main(argv: Sequence[str], prog: str) -> int:
    """`tbhbdev cue path`."""
    if list(argv) != ["path"]:
        sys.stderr.write(f"usage: {prog} path\n")
        return 2
    try:
        path = resolve()
    except CUEError as exc:
        sys.stderr.write(f"{prog}: {exc}\n")
        return 1
    sys.stdout.write(f"{path}\n")
    return 0
