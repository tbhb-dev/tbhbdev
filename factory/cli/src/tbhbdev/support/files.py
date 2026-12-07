"""Durable file write and read helpers."""

import os
import tempfile
from pathlib import Path

AGENT_STATE = "tbhbdev-state"


def agent_state_dir(parent: Path) -> Path:
    """Reuse an existing state directory so both builds see the same records."""
    current = parent / AGENT_STATE
    if current.exists():
        return current
    # Earlier builds kept their records directly under a tbhb-prefixed directory.
    prior = [
        path
        for path in parent.glob("tbhb-*")
        if path.is_dir() and not path.is_symlink()
    ]
    return prior[0] if len(prior) == 1 else current


def sync_directory(path: Path, *, follow_symlinks: bool = True) -> None:
    """Flush directory entries for PATH to disk."""
    flags = os.O_RDONLY | os.O_DIRECTORY
    if not follow_symlinks:
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_atomic(path: Path, text: str) -> None:
    """Replace PATH with a complete, mode-600 file on the same filesystem."""
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        Path(temporary).replace(path)
    except BaseException:
        failed = Path(tempfile.mkdtemp(prefix=".failed-", dir=path.parent))
        Path(temporary).replace(failed / "incomplete")
        raise
    sync_directory(path.parent)


def read_text(path: Path) -> str | None:
    """Return PATH's text, or None when it does not exist."""
    try:
        return path.read_text()
    except FileNotFoundError:
        return None
