# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the CLI lock primitives."""

import errno
import os
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import pytest

from tbhbdev.support import locks

if TYPE_CHECKING:
    from pathlib import Path


def test_nonblocking_acquisition_returns_while_the_file_is_locked(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lock"
    path.touch()
    with ThreadPoolExecutor(max_workers=1) as workers, path.open("rb") as competing:
        with locks.locked_path(path, os.O_RDONLY):
            attempted = workers.submit(
                locks.acquire, competing.fileno(), blocking=False
            )
            with pytest.raises(BlockingIOError):
                attempted.result(timeout=5)
        locks.acquire(competing.fileno(), blocking=False)


def test_locked_path_can_lock_a_directory(tmp_path: Path) -> None:
    with locks.locked_path(tmp_path, os.O_DIRECTORY):
        competing = os.open(tmp_path, os.O_DIRECTORY)
        try:
            with pytest.raises(BlockingIOError):
                locks.acquire(competing, blocking=False)
        finally:
            os.close(competing)


def test_locked_path_rejects_a_symlink_when_no_follow_is_requested(
    tmp_path: Path,
) -> None:
    target = tmp_path / "target"
    target.touch()
    path = tmp_path / "lock"
    path.symlink_to(target)
    with (
        pytest.raises(OSError, match=os.strerror(errno.ELOOP)) as error,
        locks.locked_path(path, os.O_RDONLY | os.O_NOFOLLOW),
    ):
        pytest.fail("opened the symlink target")
    assert error.value.errno == errno.ELOOP
