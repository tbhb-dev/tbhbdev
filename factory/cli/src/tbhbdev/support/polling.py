"""Poll a condition until it holds or a deadline passes."""

import time
from typing import TYPE_CHECKING

from tenacity import Retrying, retry_if_result, wait_fixed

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
    return Retrying(
        sleep=sleep or time.sleep,
        retry=retry_if_result(lambda ready: not ready),
        wait=wait_fixed(interval),
        stop=lambda _: monotonic() >= deadline,
        retry_error_callback=lambda _: False,
    )(condition)
