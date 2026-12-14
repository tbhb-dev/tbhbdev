# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for ordered rule selection."""

from tbhbdev.support import rules


def test_first_match_skips_failures_and_stops_on_a_match() -> None:
    def must_not_run(_: str) -> bool:
        raise AssertionError

    table = [(str.isdigit, 3), (str.islower, 0), (must_not_run, 4)]
    assert rules.first_match("abc", table) == 0
    assert rules.first_match("ABC", table[:2]) is None
