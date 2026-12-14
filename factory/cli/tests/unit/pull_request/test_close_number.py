# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the issue number argument of tbhbdev issue close."""

import argparse

import pytest

from tbhbdev.pull_request import close


@pytest.mark.parametrize(("text", "number"), [("3", 3), ("#3", 3), ("#12", 12)])
def test_issue_number_accepts_n_or_hash_n(text: str, number: int) -> None:
    assert close.issue_number(text) == number


@pytest.mark.parametrize("text", ["0", "#0", "#", "", "#x", "1.5", "-1", "##3"])
def test_issue_number_rejects_a_bad_number(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="expected N or #N"):
        close.issue_number(text)
