"""Durable atomic write, directory sync, and read-text-or-None helpers."""

import os
import stat
from pathlib import Path

import pytest

from tbhbdev.support import files


def test_write_atomic_creates_mode_600_and_syncs_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.txt"
    target.write_text("old\n")
    replace = Path.replace
    sync = os.fsync
    events: list[str] = []

    def synced(fd: int) -> None:
        is_dir = stat.S_ISDIR(os.fstat(fd).st_mode)
        assert target.read_text() == ("new\n" if is_dir else "old\n")
        events.append("dir-sync" if is_dir else "file-sync")
        sync(fd)

    def replaced(path: Path, destination: Path) -> Path:
        assert target.read_text() == "old\n"
        assert path.parent == tmp_path
        assert path.read_text() == "new\n"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        events.append("replace")
        return replace(path, destination)

    monkeypatch.setattr(os, "fsync", synced)
    monkeypatch.setattr(Path, "replace", replaced)
    previous = os.umask(0)
    try:
        files.write_atomic(target, "new\n")
    finally:
        os.umask(previous)
    assert target.read_text() == "new\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert events == ["file-sync", "replace", "dir-sync"]


def test_write_atomic_interrupted_before_rename_preserves_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.txt"
    target.write_text("old\n")

    replace = Path.replace

    def failing_replace(path: Path, destination: Path) -> Path:
        if destination == target:
            raise OSError
        return replace(path, destination)

    monkeypatch.setattr(Path, "replace", failing_replace)
    with pytest.raises(OSError, match=r"^$"):
        files.write_atomic(target, "new\n")
    assert target.read_text() == "old\n"
    failed = list(tmp_path.glob(".failed-*/incomplete"))
    assert len(failed) == 1
    assert failed[0].read_text() == "new\n"


def test_sync_directory_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []
    original_open = os.open

    def checked_open(
        path: str | os.PathLike[str], flags: int, mode: int = 0o777
    ) -> int:
        if path == tmp_path:
            seen.append(flags)
        return original_open(path, flags, mode)

    monkeypatch.setattr(os, "open", checked_open)
    files.sync_directory(tmp_path)
    files.sync_directory(tmp_path, follow_symlinks=False)
    assert seen == [
        os.O_RDONLY | os.O_DIRECTORY,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    ]


def test_read_text_returns_text_or_none(tmp_path: Path) -> None:
    missing = tmp_path / "missing.txt"
    assert files.read_text(missing) is None
    missing.write_text("hello\n")
    assert files.read_text(missing) == "hello\n"
