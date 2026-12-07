# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Tests for GitHub repository name validation."""

import pytest

from tbhbdev.support.github import valid_repo


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("acme/widget", True),
        ("example-org/.github", True),
        ("Example-Org/.GitHub", True),
        ("a.b/c..d", True),
        ("a.b/.b.", True),
        ("a_b/c-d", True),
        ("acme", False),
        ("a/b/c", False),
        ("", False),
        ("/r", False),
        ("o/", False),
        ("../r", False),
        ("./r", False),
        ("a/.", False),
        ("a/..", False),
        (".a/b", False),
        ("..a/b", False),
        ("a/b c", False),
        ("a/b\n", False),
        ("a/b?x=1", False),
        ("a/b#frag", False),
        ("a/b%2e", False),
    ],
)
def test_valid_repo(name: str, expected: bool) -> None:
    assert valid_repo(name) is expected
