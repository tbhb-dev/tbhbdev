"""Run Git and return its status and standard output."""

import subprocess  # nosec B404
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def git(
    *args: str, cwd: Path | None = None, executable: str = "git"
) -> tuple[int, str]:
    """Run git; return its exit code and stdout without trailing newlines.

    A `cwd` that no longer exists is exit 128, git's own status for a
    directory it can't use.
    """
    try:
        result = subprocess.run(  # nosec B603 B607
            [executable, *args],
            capture_output=True,
            text=True,
            cwd=cwd,
            check=False,
        )
    except OSError:
        return 128, ""
    return result.returncode, result.stdout.strip("\n")
