# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Collect the material of a pull request from a fake gh."""

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent.driver import pull_history
from tbhbdev.agent.model import Invalid
from tbhbdev.support import tools

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tbhbdev.support.json import JSON

BOT = "tbhb-dev-agent-reviews[bot]"
PULL = "repos/o/r/pulls/7"
CHECKS = "repos/o/r/commits/abc/check-runs"


def page(path: str, number: int = 1) -> str:
    return f"{path}?per_page=100&page={number}"


def review(number: int, login: str, body: str = "") -> JSON:
    return {
        "id": number,
        "user": {"login": login},
        "state": "COMMENTED",
        "commit_id": "abc",
        "submitted_at": f"day {number}",
        "body": body,
    }


def comment(number: int, review_id: int, login: str, **fields: object) -> JSON:
    base: JSON = {"id": number, "pull_request_review_id": review_id, "path": "a.py"}
    return base | {"user": {"login": login}, "body": f"text {number}"} | fields


def serve(monkeypatch: pytest.MonkeyPatch, answers: dict[str, object]) -> list[str]:
    """Answer each read from ``answers``; a path it lacks fails."""
    reads: list[str] = []

    def gh(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        command, path = argv
        assert command == "api"
        reads.append(path)
        if path not in answers:
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 404\n")
        answer = answers[path]
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return subprocess.CompletedProcess(argv, 0, text, "")

    monkeypatch.setattr(tools, "gh", gh)
    return reads


def empty() -> dict[str, object]:
    return {
        page(f"{PULL}/reviews"): [],
        page(f"{PULL}/comments"): [],
        page(CHECKS): {"check_runs": []},
    }


def test_nothing_to_show(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, empty())
    assert pull_history.material("o/r", 7, "", "abc") == (
        ("Issues", "The description names no issue."),
        ("Earlier reviews", "There is no earlier review."),
        ("Checks at the head", "There is no check at the head."),
    )


def test_material(monkeypatch: pytest.MonkeyPatch) -> None:
    first = [review(1, BOT, "first"), *(review(9, "other") for _ in range(99))]
    others = [comment(n, 9, "other") for n in range(100)]
    reads = serve(
        monkeypatch,
        {
            "repos/o/r/issues/3": {"title": "A title", "body": "Its body."},
            page(f"{PULL}/reviews"): first,
            page(f"{PULL}/reviews", 2): [review(2, "tbhb")],
            page(f"{PULL}/comments"): others,
            page(f"{PULL}/comments", 2): [
                comment(201, 1, BOT, line=None, original_line=4),
                comment(202, 2, "tbhb", line=5, in_reply_to_id=201),
                comment(203, 1, BOT, line=None, original_line=None),
            ],
            page(CHECKS): {
                "check_runs": [
                    {"name": "lint", "conclusion": "success", "status": "completed"},
                    {"name": "test", "conclusion": None, "status": "queued"},
                ]
            },
        },
    )
    body = "See Issue: O/R#3 and Issue: x/y#4.\nIssue: O/R#3"
    issues, reviews, checks = pull_history.material("o/r", 7, body, "abc")
    assert issues[1] == (
        "O/R#3: A title\n\nIts body.\n\n"
        "x/y#4: in another repository, so its text is left out."
    )
    assert reviews[1] == (
        "Review 2 by tbhb (the operator)\nState: COMMENTED\nCommit: abc\n"
        "Date: day 2\n\n(no text)\n\n"
        "Comment 202 by tbhb (the operator) on a.py:5, a reply to 201\ntext 202\n\n"
        f"Review 1 by {BOT}\nState: COMMENTED\nCommit: abc\nDate: day 1\n\nfirst\n\n"
        f"Comment 201 by {BOT} on a.py:4 (outdated)\ntext 201\n\n"
        f"Comment 203 by {BOT} on a.py\ntext 203"
    )
    assert checks[1] == "lint: success\ntest: queued"
    assert [path for path in reads if "issues" in path] == ["repos/o/r/issues/3"]


@pytest.mark.parametrize(
    ("answers", "why"),
    [
        ({}, "HTTP 404"),
        ({page(f"{PULL}/reviews"): "<html>"}, "gh returned no JSON"),
        (
            {
                page(f"{PULL}/reviews", n): [review(n, "other")] * 100
                for n in range(1, 12)
            },
            "fills 10 pages",
        ),
    ],
)
def test_a_read_that_cannot_finish(
    monkeypatch: pytest.MonkeyPatch, answers: dict[str, object], why: str
) -> None:
    reads = serve(monkeypatch, answers)
    with pytest.raises(Invalid, match=why):
        pull_history.material("o/r", 7, "", "abc")
    assert len(reads) <= 10
