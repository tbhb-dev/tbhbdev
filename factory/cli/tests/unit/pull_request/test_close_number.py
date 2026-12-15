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


def test_close_issue_accepts_hash_number_with_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[object] = []

    def fake_closer(_env: object, _wf: object) -> str:
        return "Generated-by: agent"

    def fake_view(kind: str, number: int, repo: str) -> dict[str, str]:
        seen.append((kind, number, repo))
        return {"state": "OPEN", "url": "https://github.com/octo/demo/issues/3"}

    def fake_comment(*_args: object) -> str:
        return "Closed.\n"

    def fake_run(words: list[str], **_kw: object) -> int:
        seen.append(words[:5])
        return 0

    monkeypatch.setattr(close, "closer", fake_closer)
    monkeypatch.setattr(close, "view", fake_view)
    monkeypatch.setattr(close, "close_comment", fake_comment)
    monkeypatch.setattr(close, "run_close", fake_run)
    argv = ["issue", "close", "#3", "--repo", "octo/demo", "--reason", "completed"]
    assert close.main(argv, env={}) == 0
    assert seen == [
        ("issue", 3, "octo/demo"),
        ["issue", "close", "3", "--repo", "github.com/octo/demo"],
    ]
