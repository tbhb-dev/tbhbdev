"""Run git in scratch repositories with an isolated home, config and identity."""

import os
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

IDENTITY = {
    f"GIT_{role}_{field}": value
    for role in ("AUTHOR", "COMMITTER")
    for field, value in (("NAME", "test"), ("EMAIL", "test@example.invalid"))
}
ISOLATION = {
    "HOME": "/nonexistent",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
}


def git(path: Path, *args: str, data: str | None = None) -> str:
    """Return the stripped output of `git -C PATH ARGS`, feeding DATA to stdin.

    The child sees only `PATH`, the scratch identity, any commit date the test
    exports and no user or system config, so a host's own git settings never
    reach a test. A failing command raises `CalledProcessError` with git's
    stderr attached.
    """
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(path), *args],
        input=data,
        env={
            "PATH": os.environ["PATH"],
            **{
                name: value
                for name, value in os.environ.items()
                if name.startswith("GIT_") and name.endswith("_DATE")
            },
            **ISOLATION,
            **IDENTITY,
        },
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
