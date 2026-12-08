"""Migrate agent state and atomically replace harness configuration files."""

import os
import re
import shutil
import stat
import sys
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from tbhbdev.install.model import PROG, InstallError
from tbhbdev.install.settings import format_config, parse_config
from tbhbdev.support.files import AGENT_STATE, LEGACY_AGENT_STATE, sync_directory
from tbhbdev.support.locks import locked_path

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import IO

    from tbhbdev.install.model import Json


def migrate_state(parent: Path, *, dry_run: bool) -> int:
    """Move or merge the previous state directory into the current name."""
    old = parent / LEGACY_AGENT_STATE
    new = parent / AGENT_STATE
    try:
        old.lstat()
    except FileNotFoundError:
        return 0
    except OSError as exc:
        print(f"{PROG}: cannot read state at {old}: {exc}", file=sys.stderr)
        return 1
    try:
        with locked_path(parent, os.O_RDONLY | os.O_DIRECTORY):
            try:
                _require_state_directory(old)
            except FileNotFoundError:
                return 0  # Another installer finished while this one waited.
            merge = new.exists(follow_symlinks=False)
            if merge:
                _require_state_directory(new)
            if dry_run:
                print(f"would {'merge' if merge else 'move'} {old} to {new}")
            elif merge:
                with TemporaryDirectory(dir=new, prefix=".migrate-") as directory:
                    copied = dict(_copy_state(old, new, Path(directory) / "copy"))
                    for source, kept in copied.items():
                        _verify_state_entry(source, kept)
                        if not source.is_dir(follow_symlinks=False):
                            continue
                        if any(child not in copied for child in source.iterdir()):
                            print(
                                f"{PROG}: cannot verify state added to {source}",
                                file=sys.stderr,
                            )
                            return 1
                        sync_directory(kept, follow_symlinks=False)
                shutil.rmtree(old)
                print(f"merged {old} into {new}")
            else:
                old.rename(new)
                print(f"moved {old} to {new}")
            return 0
    except (InstallError, OSError) as exc:
        print(f"{PROG}: cannot move state from {old} to {new}: {exc}", file=sys.stderr)
        return 1


def _require_state_directory(path: Path) -> None:
    if not stat.S_ISDIR(path.lstat().st_mode):
        message = f"{path} is not a directory"
        raise InstallError(message)


def _same_state_entry(source: Path, kept: Path) -> bool:
    if source.is_symlink():
        return kept.is_symlink() and source.readlink() == kept.readlink()
    if source.is_dir(follow_symlinks=False):
        return kept.is_dir(follow_symlinks=False)
    return (
        source.is_file(follow_symlinks=False)
        and kept.is_file(follow_symlinks=False)
        and source.read_bytes() == kept.read_bytes()
    )


def _verify_state_entry(source: Path, kept: Path) -> None:
    if not _same_state_entry(source, kept):
        message = f"cannot verify {source} was kept in {kept}"
        raise InstallError(message)


def _copy_state(
    source: Path, target: Path, staged: Path
) -> Iterator[tuple[Path, Path]]:
    """Copy a tree, yielding each source and the path that keeps its contents."""
    mode = source.lstat().st_mode
    directory = stat.S_ISDIR(mode)
    kept = target
    if target.exists(follow_symlinks=False) and not (
        directory and target.is_dir(follow_symlinks=False)
    ):
        legacy = target.with_name(f"{target.name}.legacy")
        kept, index = legacy, 0
        while kept.exists(follow_symlinks=False) and not _same_state_entry(
            source, kept
        ):
            index += 1
            kept = legacy.with_name(f"{legacy.name}.{index}")
    if directory:
        kept.mkdir(mode=stat.S_IMODE(mode), exist_ok=True)
        for child in sorted(source.iterdir()):
            yield from _copy_state(child, kept / child.name, staged)
        yield source, kept
        return

    already_kept = kept.exists(follow_symlinks=False)
    if not already_kept:
        shutil.copy2(source, staged, follow_symlinks=False)
        _verify_state_entry(source, staged)
        if stat.S_ISREG(mode):
            with staged.open("rb") as stream:
                os.fsync(stream.fileno())
        os.link(staged, kept, follow_symlinks=False)
        staged.unlink()
    if kept != target and stat.S_ISREG(mode) and target.is_file(follow_symlinks=False):
        if target.suffix in {".log", ".jsonl"}:
            legacy_log, current = kept.read_bytes(), target.read_bytes()
            if legacy_log and not legacy_log.endswith(b"\n"):
                legacy_log += b"\n"
            # On retry, the archive and the prepended lines may already exist.
            if not (already_kept and current.startswith(legacy_log)):
                _replace_state_contents(target, staged, current, legacy_log + current)
        elif target.suffix == ".json" and (
            source.parent.name == "sessions"
            or (
                source.parent.name == LEGACY_AGENT_STATE
                and re.fullmatch(r"[0-9a-f]{16}", source.stem)
            )
        ):
            # Preserve malformed records in their original form.
            with suppress(InstallError, UnicodeDecodeError):
                current = target.read_bytes()
                record = parse_config(current.decode())
                merged = {**parse_config(kept.read_text()), **record}
                if merged != record:
                    _replace_state_contents(
                        target, staged, current, format_config(merged).encode()
                    )
    yield source, kept


def _replace_state_contents(
    target: Path, staged: Path, current: bytes, merged: bytes
) -> None:
    if current == merged:
        return
    with staged.open("wb") as stream:
        stream.write(merged)
        shutil.copymode(target, staged)
        stream.flush()
        os.fsync(stream.fileno())
    if target.read_bytes() != current:
        message = f"{target} changed while merging state"
        raise OSError(message)
    staged.replace(target)
    if target.read_bytes() != merged:
        message = f"cannot verify merged state in {target}"
        raise OSError(message)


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
