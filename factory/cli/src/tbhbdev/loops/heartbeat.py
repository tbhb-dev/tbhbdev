"""The heartbeat loop: one structured line per pass until a stop is asked for."""

import json
from typing import TYPE_CHECKING

from tbhbdev.support.timestamps import utc_offset_now

if TYPE_CHECKING:
    from collections.abc import Callable


def run(
    interval: float,
    wait: Callable[[float], bool],
    emit: Callable[[str], None],
) -> int:
    """Emit a JSON line, then WAIT for INTERVAL seconds; stop when WAIT says to.

    WAIT returns True once a stop has been asked for. Returns the pass count.
    """
    passes = 0
    while True:
        passes += 1
        record = {"loop": "heartbeat", "pass": passes, "at": utc_offset_now()}
        emit(json.dumps(record))
        if wait(interval):
            return passes
