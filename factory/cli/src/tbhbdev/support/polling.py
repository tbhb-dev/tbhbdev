"""Poll a condition until it holds or a deadline passes."""

import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


def until(condition: Callable[[], bool], *, deadline: float, interval: float) -> bool:
    """Return whether the condition held before the monotonic deadline.

    The condition is checked once before the deadline is read, so it runs at
    least once even when the deadline has passed.
    """
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)
    return True
