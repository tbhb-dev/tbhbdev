# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the issue number argument of tbhbdev issue close."""

import argparse
from typing import TYPE_CHECKING

import pytest

from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.mark.parametrize(("text", "number"), [("3", 3), ("#3", 3), ("#12", 12)])
def test_issue_number_accepts_n_or_hash_n(text: str, number: int) -> None:
    assert close.issue_number(text) == number


@pytest.mark.parametrize("text", ["0", "#0", "#", "", "#x", "1.5", "-1", "##3"])
def test_issue_number_rejects_a_bad_number(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="expected N or #N"):
        close.issue_number(text)


def test_close_issue_accepts_hash_number_with_repo(
    mocker: MockerFixture,
) -> None:
    seen: list[object] = []

    def fake_view(
        kind: str, number: int, repo: str | None = None, *, resume: bool = False
    ) -> dict[str, str]:
        assert resume is True
        seen.append((kind, number, repo))
        return {"state": "OPEN", "url": "https://github.com/octo/demo/issues/3"}

    def fake_run(words: list[str], *, dry_run: bool = False) -> int:
        seen.append((words[:5], dry_run))
        return 0

    mocker.patch.object(
        close, "closer", autospec=True, return_value="Generated-by: agent"
    )
    mocker.patch.object(close, "view", autospec=True, side_effect=fake_view)
    mocker.patch.object(close, "close_comment", autospec=True, return_value="Closed.\n")
    mocker.patch.object(close, "run_close", autospec=True, side_effect=fake_run)
    mocker.patch.object(close, "set_done", autospec=True)
    argv = ["issue", "close", "#3", "--repo", "octo/demo", "--reason", "completed"]
    assert close.main(argv, env={}) == 0
    assert seen == [
        ("issue", 3, "octo/demo"),
        (["issue", "close", "3", "--repo", "github.com/octo/demo"], False),
    ]
