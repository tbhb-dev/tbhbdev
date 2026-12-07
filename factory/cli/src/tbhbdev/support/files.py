"""Durable file write and read helpers."""

import os
import stat
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import TextIO

_RUN_LOG_MODE = 0o640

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


def _log_fd(path: str, flags: int) -> int:
    fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    try:
        if stat.S_IMODE(os.fstat(fd).st_mode) != _RUN_LOG_MODE:
            os.fchmod(fd, _RUN_LOG_MODE)
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_log(path: Path) -> TextIO:
    """Open a run log and enable read access for its inherited Alloy ACL."""
    return open(path, "a", encoding="utf-8", opener=_log_fd)


def append_text(path: Path, text: str) -> None:
    if path.suffix == ".log":
        stream = open_log(path)
    else:
        fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        stream = os.fdopen(fd, "a")
    with stream as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
