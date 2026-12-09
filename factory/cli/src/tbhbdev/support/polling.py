"""Poll a condition until it holds or a deadline passes."""

import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


def until(
    condition: Callable[[], bool],
    *,
    deadline: float,
    interval: float,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> bool:
    """Return whether the condition held before the monotonic deadline.

    The condition is checked once before the deadline is read, so it runs at
    least once even when the deadline has passed. The clock defaults to `time`.
    """
    monotonic = monotonic or time.monotonic
    sleep = sleep or time.sleep
    while not condition():
        if monotonic() >= deadline:
            return False
        sleep(interval)
    return True
