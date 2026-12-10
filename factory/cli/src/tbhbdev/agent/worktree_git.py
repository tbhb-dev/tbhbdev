"""Run Git with host-controlled options during clone preparation."""

lazy from pathlib import Path

from tbhbdev.agent import host_tools
from tbhbdev.support import git as git_repo


def run(clone: Path, *args: str, token: str | None = None) -> str:
    """Run `git` from the host tool search path in `clone` with hardened options."""
    return git_repo.run_git(
        clone,
        *args,
        executable=host_tools.resolve("git"),
        path=host_tools.search(),
        token=token,
    )
