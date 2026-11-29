"""Copy a Codex run's rollout files into an owner-only directory."""

import os
import shutil
from pathlib import Path

_SUFFIXES = (".jsonl", ".jsonl.zst")


def keep_rollouts(codex_home: Path, destination: Path) -> None:
    """Copy each regular rollout file under CODEX_HOME/sessions to DESTINATION.

    Links are skipped, as is every file that is not a rollout. DESTINATION and
    its parent are created owner-only, and only when there is a file to copy.
    """
    sessions = codex_home / "sessions"
    if sessions.is_symlink():
        return
    for directory, _, names in os.walk(sessions):
        for name in sorted(names):
            if name.startswith("rollout-") and name.endswith(_SUFFIXES):
                copy_file(Path(directory) / name, destination)


def copy_file(source: Path, destination: Path) -> None:
    if source.is_symlink():
        return
    for directory in (destination.parent, destination):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    with (
        os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as read,
        os.fdopen(os.open(destination / source.name, flags, 0o600), "wb") as write,
    ):
        os.fchmod(write.fileno(), 0o600)
        shutil.copyfileobj(read, write)
