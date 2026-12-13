"""Find and run prek for Git hook installation."""

import subprocess  # nosec B404
import sys
from typing import TYPE_CHECKING

from tbhbdev.install.model import InstallError
from tbhbdev.support.git import git
from tbhbdev.support.resolve import resolve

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


def run_prek_checked(prek: list[str], top: Path, *args: str) -> None:
    """Run prek, pass through its output, and stop on failure."""
    done = prek_run(prek, top, *args)
    print(done.stdout, end="")
    print(done.stderr, end="", file=sys.stderr)
    if done.returncode != 0:
        message = f"prek {' '.join(args)} failed"
        raise InstallError(message)


def remove_prek_registrations(prek: list[str], top: Path, *stages: str) -> None:
    """Unregister the repo-local prek hooks being installed as files."""
    _, managed = git("config", "--local", "--get-all", "prek.managedHook", cwd=top)
    registered = set(managed.splitlines())
    # Uninstall removes file hooks too, so name only registered stages.
    args = [
        arg for stage in stages if stage in registered for arg in ("--hook-type", stage)
    ]
    if args:
        run_prek_checked(prek, top, "uninstall", "--scope", "repo", *args)
