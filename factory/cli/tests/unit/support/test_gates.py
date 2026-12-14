# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for ordered gate failures."""

from tbhbdev.support import gates


def test_blockers_preserves_failed_check_order() -> None:
    checks = [(False, "first"), (True, "passed"), (False, "second")]
    assert gates.blockers(iter(checks)) == ["first", "second"]
    assert gates.blockers([]) == []
