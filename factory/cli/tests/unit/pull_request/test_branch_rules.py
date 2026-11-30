# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request branch rules."""

from tbhbdev.pull_request import branch_rules as pr_branch_rules


def test_refusal_reason_decodes_invalid_bytes_and_joins_streams() -> None:
    assert pr_branch_rules.refusal_reason(b"bad \xff byte\n", b"and\r\nmore") == (
        "bad \ufffd byte and more"
    )
