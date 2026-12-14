# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Compute available capacity."""


def remaining(*, limit: int, used: int) -> int:
    """Return how many more items fit under a limit."""
    return max(0, limit - used)
