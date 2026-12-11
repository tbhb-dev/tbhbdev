# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Append a refusal line to the run log named by ``TBHBDEV_RUN_LOG``."""

import os
from contextlib import suppress
from pathlib import Path

from tbhbdev.support.files import append_text

RUN_LOG_ENV = "TBHBDEV_RUN_LOG"


def record_refusal(command: str, message: str) -> None:
    """Append ``refusal: <command>: <first line>``; do nothing without a run log."""
    path = os.environ.get(RUN_LOG_ENV)
    if not path:
        return
    lines = message.splitlines()
    first = lines[0] if lines else ""
    with suppress(OSError, ValueError):
        append_text(Path(path), f"refusal: {command}: {first}\n")
