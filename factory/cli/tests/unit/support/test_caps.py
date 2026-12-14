# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for capacity accounting."""

from tbhbdev.support import caps


def test_remaining_stops_at_zero() -> None:
    assert caps.remaining(limit=5, used=2) == 3
    assert caps.remaining(limit=5, used=5) == 0
    assert caps.remaining(limit=5, used=7) == 0
