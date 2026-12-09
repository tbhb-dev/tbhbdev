"""Descriptor-test fixture that substitutes root credentials on real files."""

import os
from pathlib import Path

import pytest


@pytest.fixture
def trusted_tree(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Test descriptors on real files while substituting root credentials only."""
    original = os.fstat
    original_stat = os.stat

    def root_stat(fd: int) -> os.stat_result:
        actual = original(fd)
        fields = list(actual)
        fields[4] = 0
        # pytest's ancestors may be group writable. Product checks stay strict.
        fields[0] = actual.st_mode & ~0o022
        return os.stat_result(fields, {"st_mtime_ns": actual.st_mtime_ns})

    def root_path_stat(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes] | int,
        *,
        dir_fd: int | None = None,
        follow_symlinks: bool = True,
    ) -> os.stat_result:
        actual = original_stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
        fields = list(actual)
        fields[4] = 0
        return os.stat_result(fields, {"st_mtime_ns": actual.st_mtime_ns})

    monkeypatch.setattr(os, "stat", root_path_stat)
    monkeypatch.setattr(os, "fstat", root_stat)

    def ignore_owner(*_args: object) -> None:
        pass

    monkeypatch.setattr(os, "fchown", ignore_owner)
    return Path(os.path.realpath(tmp_path))
