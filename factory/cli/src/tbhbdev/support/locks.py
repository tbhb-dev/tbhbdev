# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exclusive locks for files and directories."""

import fcntl
import os
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


def acquire(descriptor: int, *, blocking: bool = True) -> None:
    """Lock a descriptor until close.

    Raise BlockingIOError immediately if a non-blocking acquisition is busy.
    """
    operation = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
    fcntl.flock(descriptor, operation)


@contextmanager
def locked_path(path: Path, flags: int, mode: int = 0o666) -> Generator[None]:
    """Hold a lock on a path opened with the supplied flags and creation mode."""
    descriptor = os.open(path, flags, mode)
    try:
        acquire(descriptor)
        yield
    finally:
        os.close(descriptor)
