"""Exercise run log descriptor cleanup."""

import os
from typing import TYPE_CHECKING

import pytest

from tbhbdev.support.run_log import open_log

if TYPE_CHECKING:
    from pathlib import Path


def test_log_open_failure_closes_the_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[int] = []
    real_open = os.open

    def record(path: str, flags: int, mode: int) -> int:
        opened.append(real_open(path, flags, mode))
        return opened[-1]

    def refuse(_fd: int, _mode: int) -> None:
        raise PermissionError

    monkeypatch.setattr(os, "open", record)
    monkeypatch.setattr(os, "fchmod", refuse)
    with pytest.raises(PermissionError):
        open_log(tmp_path / "run.log")
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(opened[0])
