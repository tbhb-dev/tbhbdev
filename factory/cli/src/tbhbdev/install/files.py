"""Read and atomically replace harness configuration files."""

import os
import shutil
import stat
import sys
from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tbhbdev.install.model import PROG, InstallError
from tbhbdev.install.settings import parse_config
from tbhbdev.support.files import AGENT_STATE, LEGACY_AGENT_STATE

if TYPE_CHECKING:
    from pathlib import Path
    from typing import IO

    from tbhbdev.install.model import Json


def migrate_state(parent: Path, *, dry_run: bool) -> int:
    """Move the previous state directory into the current name."""
    old = parent / LEGACY_AGENT_STATE
    new = parent / AGENT_STATE
    try:
        if not stat.S_ISDIR(old.lstat().st_mode):
            problem = f"{old} is not a directory"
        elif new.is_symlink() or new.exists():
            if not old.is_dir():
                return 0
            problem = f"{new} already exists"
        elif dry_run:
            print(f"would move {old} to {new}")
            return 0
        else:
            old.rename(new)
            print(f"moved {old} to {new}")
            return 0
    except FileNotFoundError:
        return 0
    except OSError as exc:
        problem = str(exc)
    print(f"{PROG}: cannot move state from {old} to {new}: {problem}", file=sys.stderr)
    return 1


def read_text(path: Path) -> str | None:
    """A config's text, None when it is missing."""
    try:
        return path.read_text()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        message = f"it cannot be read ({exc})"
        raise InstallError(message) from exc


def read_config(path: Path) -> tuple[str | None, Json]:
    """Read a JSON config, keeping its original text for backups and diffs."""
    text = read_text(path)
    return text, parse_config(text)


def stamp() -> str:
    """The current UTC time, for backup names."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def free_name(path: Path) -> Path:
    """`path`, or `path.N` for the first N that names nothing yet."""
    found, n = path, 1
    while found.exists() or found.is_symlink():
        found = path.with_name(f"{path.name}.{n}")
        n += 1
    return found


def open_tmp(tmp: Path, mode: int | None) -> IO[str]:
    """Open the temporary file for writing, created with MODE when given."""
    if mode is None:
        return tmp.open("w")
    return os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w")


def check_unchanged(target: Path, old: str | None) -> None:
    """Raise InstallError when TARGET no longer holds OLD (None: not checked).

    Text that isn't UTF-8 can't equal OLD, so it counts as a change.
    """
    try:
        changed = old is not None and target.read_text() != old
    except UnicodeDecodeError:
        changed = True
    if changed:
        message = f"{target} changed while it was being written"
        raise InstallError(message)


def write_config(
    path: Path, old: str | None, new: str, *, new_file_mode: int | None = None
) -> Path | None:
    """Replace a config atomically, backing up the old one; return the backup.

    The new text is synced to disk before it replaces the old. On any failure
    the temporary file goes, and the OSError becomes an InstallError.
    NEW_FILE_MODE sets the permissions at creation when there is no old file.
    For an existing file, the replacement and backup keep its permissions.
    The file is read again just before the replace, and an edit since OLD was
    read aborts the write. An edit in the gap between that read and the replace
    is still lost; the backup keeps it.
    """
    target = path.resolve()
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    backup = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if old is not None:
            name = f"{target.name}.tbhbdev-backup.{stamp()}"
            backup = free_name(target.with_name(name))
            shutil.copy2(target, backup)
        with open_tmp(tmp, new_file_mode if old is None else None) as out:
            out.write(new)
            out.flush()
            os.fsync(out.fileno())
        if old is not None:
            shutil.copymode(target, tmp)
        check_unchanged(target, old)
        tmp.replace(target)
    except (OSError, InstallError) as exc:
        # The temporary file may never have been made, or its directory may not
        # exist, so whatever unlink says is beside the point.
        with suppress(OSError):
            tmp.unlink()
        raise InstallError(str(exc)) from exc
    return backup
