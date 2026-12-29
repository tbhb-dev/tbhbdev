"""Run Git with host-controlled options during clone preparation."""

lazy from pathlib import Path

from tbhbdev.support import git as git_repo
from tbhbdev.support import host_tools


def run(clone: Path, *args: str, token: str | None = None) -> str:
    """Run `git` from the host tool search path in `clone` with hardened options."""
    return git_repo.run_git(
        clone,
        *args,
        executable=host_tools.resolve("git"),
        path=host_tools.search(),
        token=token,
    )


def read_bytes(clone: Path, *args: str) -> bytes:
    """Like `run`, but return the exact bytes of stdout, or raise `Invalid`."""
    return git_repo.read_bytes(
        clone, *args, executable=host_tools.resolve("git"), path=host_tools.search()
    )
