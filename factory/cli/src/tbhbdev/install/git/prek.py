"""Find and run prek for Git hook installation."""

import subprocess  # nosec B404
import sys
from typing import TYPE_CHECKING

from tbhbdev.install.model import InstallError
from tbhbdev.pinned_tools.resolve import resolve

if TYPE_CHECKING:
    from pathlib import Path


def find_prek(top: Path) -> list[str]:
    """Find the prek executable for this work tree."""
    try:
        return [resolve("prek", top)]
    except (SystemExit, OSError, ValueError) as exc:
        raise InstallError(str(exc)) from exc


def prek_run(
    prek: list[str], top: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    """Run prek in the work tree, its output passed through."""
    # check=False is subprocess.run's default, so dropping it changes nothing.
    return subprocess.run(  # nosec B603
        [*prek, *args],
        cwd=top,
        check=False,  # pragma: no mutate
        text=True,
        capture_output=True,
    )


def prek_install(prek: list[str], top: Path, *args: str) -> None:
    """Run `prek install ARGS`; stop on failure."""
    done = prek_run(prek, top, "install", *args)
    print(done.stdout, end="")
    print(done.stderr, end="", file=sys.stderr)
    if done.returncode != 0:
        message = f"prek install {' '.join(args)} failed"
        raise InstallError(message)
