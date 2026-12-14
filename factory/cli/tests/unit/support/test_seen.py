# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for retaining the first unseen item per key."""

from tbhbdev.support import seen


def test_unseen_skips_prior_keys_and_duplicates_in_order() -> None:
    previous = {"a"}
    rows = [(1, "b"), (2, "a"), (3, "c"), (4, "b")]
    assert list(seen.unseen(iter(rows), previous, key=lambda row: row[1])) == [
        (1, "b"),
        (3, "c"),
    ]
    assert previous == {"a"}
