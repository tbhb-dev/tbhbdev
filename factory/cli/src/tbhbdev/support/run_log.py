"""Open and append to run logs and other run records."""

import os
import stat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from typing import TextIO


_RUN_LOG_MODE = 0o640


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
