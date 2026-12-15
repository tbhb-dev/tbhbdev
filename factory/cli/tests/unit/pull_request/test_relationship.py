# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Relationship retries through gh and a durable issue journal."""

import argparse
import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from tbhbdev import issue_link
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.pull_request import relationship

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from pytest_mock import MockerFixture

ISSUE = "/repos/example/demo/issues/7"
TARGET = "/repos/example/demo/issues/9"
BLOCKERS = f"{ISSUE}/dependencies/blocked_by"
CHILDREN = f"{ISSUE}/sub_issues"
DOWN = (4, "unexpected response", "lost reply")
MISSING = (1, None, "gh: Not Found (HTTP 404)")
UNBLOCK = ["unblock", "example/demo#7", "--by", "example/demo#9"]
UNLINK = ["unlink-sub", "example/demo#7", "example/demo#9"]
DUP_UNLINK = ["link", "example/demo#7", "--remove", "--duplicate-of", "example/demo#9"]
UNPROC: dict[str, object] = {"data": None, "errors": [{"type": "UNPROCESSABLE"}]}
INTERN: dict[str, object] = {"data": None, "errors": [{"type": "INTERNAL"}]}
PART: dict[str, object] = {"data": {"ok": 1}, "errors": [{"type": "UNPROCESSABLE"}]}
GQL = "POST graphql"
D7 = (f"GET {ISSUE}", {"id": 107, "node_id": "DUP"})
C9 = (f"GET {TARGET}", {"id": 109, "node_id": "CANON"})
type Reply = tuple[str, object]


@pytest.fixture
def github(
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[Callable[..., None]]:
    replies: list[Reply] = []

    def gh(argv: list[str], **_kwargs: str) -> subprocess.CompletedProcess[str]:
        route, answer = replies.pop(0)
        assert route == " ".join(argv[3:5])
        status, body, error = answer if isinstance(answer, tuple) else (0, answer, "")
        return subprocess.CompletedProcess(
            argv,
            status,
            "" if body is None else json.dumps(body),
            f"{error}\n" if error else "",
        )

    mocker.patch.object(subprocess, "run", autospec=True, side_effect=gh)
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GH_TOKEN", "test-token")

    def queue(*answers: Reply) -> None:
        replies.extend(answers)

    yield queue
    assert replies == []


def run(argv: list[str], request_id: str = "retry") -> int:
    parser = argparse.ArgumentParser()
    verbs = parser.add_subparsers(dest="verb", required=True)
    issue_link.add_arguments(verbs.add_parser, str)
    return relationship.write_relationship(
        parser.parse_args([*argv, "--request-id", request_id])
    )


@pytest.mark.parametrize(
    ("argv", "delete", "listing"),
    [(UNBLOCK, f"{BLOCKERS}/109", BLOCKERS), (UNLINK, f"{ISSUE}/sub_issue", CHILDREN)],
)
def test_removal_retry_checks_github_and_keeps_the_receipt(
    argv: list[str],
    delete: str,
    listing: str,
    github: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = (f"GET {TARGET}", {"id": 109})
    delete = f"DELETE {delete}"
    listing = f"GET {listing}?per_page=100"
    first_page = f"{listing}&page=1"
    github(target, (delete, DOWN))
    assert run(argv) == 4
    assert capsys.readouterr().err.endswith("request ID retry\n")
    pending = IssueJournal().receipt("retry")
    assert pending is not None

    assert run([*argv[:-1], "example/demo#8"]) == 1
    assert IssueJournal().receipt("retry") == pending
    wrong_id = (f"GET {TARGET}", {"id": 110})
    invalid = (first_page, False)
    present = (first_page, [{"id": 109}])
    for reads in [(wrong_id,), (target, invalid), (target, present)]:
        github((delete, MISSING), *reads)
        assert run(argv) == 1
        assert capsys.readouterr().err.endswith("request ID retry\n")
        assert IssueJournal().receipt("retry") == pending

    full_page = [{"id": number} for number in range(100)]
    last_page: Reply = (f"{listing}&page=2", [])
    github((delete, MISSING), target, (first_page, full_page), last_page)
    assert run(argv) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["receipt"]["opaque_marker"] == pending.opaque_marker
    assert result["receipt"]["status"] == "completed"
    assert run(argv) == 0
    assert json.loads(capsys.readouterr().out) == result

    github(target, (delete, None))
    assert run(argv, "later") == 0


@pytest.mark.parametrize("app_refusal", [False, True])
def test_rejected_removal_releases_the_issue(
    app_refusal: bool,
    github: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = (f"GET {TARGET}", {"id": 109})
    if app_refusal:
        monkeypatch.setenv("GITHUB_ACTIONS", "false")
        github(target)
    else:
        github(target, (f"DELETE {ISSUE}/sub_issue", MISSING))
    assert run(UNLINK) == 1
    err = capsys.readouterr().err
    assert ("config cannot" if app_refusal else "HTTP 404") in err
    assert err.endswith("request ID retry\n")
    assert IssueJournal().receipt("retry") is None

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    github(
        ("GET /repos/example/demo/issues/8", {"id": 108}),
        (f"DELETE {ISSUE}/sub_issue", None),
    )
    assert run([*UNLINK[:-1], "example/demo#8"], "corrected") == 0


def test_multi_blocker_failure_reports_the_batch_request_id(
    github: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    github((f"GET {TARGET}", {"id": 109}), (f"DELETE {BLOCKERS}/109", DOWN))
    argv = ["link", "example/demo#7", "--remove", "--blocked-by", "example/demo#9"]
    assert run([*argv, "--blocked-by", "example/demo#10"], "batch") == 4
    assert capsys.readouterr().err.endswith("request ID batch\n")


@pytest.mark.parametrize("flags", [[], ["--remove"]])
def test_duplicate_relationship_reports_request_id_on_failure(
    flags: list[str], github: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    github((f"GET {ISSUE}", DOWN))
    assert run([*DUP_UNLINK[:2], *DUP_UNLINK[3:], *flags]) == 1
    assert capsys.readouterr().err.endswith("request ID retry\n")


_CASES = [(1, UNPROC, 1), (0, UNPROC, 1), (1, INTERN, 0), (0, PART, 0), (1, None, 0)]


_PLAN_REPLIES: list[Reply] = [
    (
        GQL,
        {
            "data": {
                "organization": {
                    "planningStatuses": {"nodes": [{"id": "PS_B", "name": "Backlog"}]}
                }
            }
        },
    ),
    (
        GQL,
        {
            "data": {
                "repository": {"issue": {"status": {"id": "PS", "name": "In review"}}}
            }
        },
    ),
]
_RESTORE_REPLIES: list[Reply] = [
    *_PLAN_REPLIES,
    (f"GET {ISSUE}", {"id": 107, "node_id": "DUP", "state": "open"}),
    (GQL, {}),
    (
        GQL,
        {
            "data": {
                "repository": {"issue": {"status": {"id": "PS", "name": "Backlog"}}}
            }
        },
    ),
]


@pytest.mark.parametrize(("status", "payload", "release"), _CASES)
def test_rejected_duplicate_unlink_releases_the_issue(
    status: int,
    payload: object,
    release: int,
    github: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    reply: object = (status, payload, "gh: error") if status else payload
    github(D7, C9, (GQL, reply))
    assert run(DUP_UNLINK) == 1
    assert capsys.readouterr().err.endswith("request ID retry\n")
    assert (IssueJournal().receipt("retry") is None) is bool(release)
    if release:
        ok = {"data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": "OPEN"}}}}
        c8 = ("GET /repos/example/demo/issues/8", {"id": 108, "node_id": "C8"})
        github(D7, c8, (GQL, ok), *_PLAN_REPLIES)
    assert run([*DUP_UNLINK[:-1], "example/demo#8"], "corrected") == int(not release)


@pytest.mark.parametrize("state", ["CLOSED", "OPEN"])
def test_duplicate_unlink_retry_reconciles_applied_unmark(
    state: str, github: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    def node(nodes: object = ()) -> Reply:
        val = {"state": state, "timelineItems": {"nodes": nodes}}
        return GQL, {"data": {"node": val}}

    steps = (
        "resolve_endpoints",
        "unlink_duplicate",
        "reopen_duplicate",
        "restore_work_status",
    )
    github(D7, C9, (GQL, DOWN))
    assert run(DUP_UNLINK) == 4
    assert capsys.readouterr().err.endswith("request ID retry\n")
    pending = IssueJournal().receipt("retry")
    assert pending is not None
    assert (pending.completed_steps, pending.pending_steps) == (steps[:1], steps[1:])
    refused = (1, UNPROC, "gh: unprocessable")
    if state == "CLOSED":
        marked = [{"__typename": "MarkedAsDuplicateEvent"}]
        for unmark, checked in [(refused, node(marked)), (UNPROC, node())]:
            github((GQL, unmark), checked)
            assert run(DUP_UNLINK) == 1
            assert IssueJournal().receipt("retry") == pending
        github((GQL, DOWN))
        assert run(DUP_UNLINK) == 4
        assert IssueJournal().receipt("retry") == pending
    ev = [{"__typename": "UnmarkedAsDuplicateEvent", "canonical": {"id": "CANON"}}]
    reopen: list[Reply] = [
        (GQL, {"data": {"reopenIssue": {"issue": {"state": "OPEN"}}}})
    ]
    tail = [*reopen, *_RESTORE_REPLIES] if state == "CLOSED" else _PLAN_REPLIES
    github((GQL, refused), node(nodes=ev), *tail)
    assert run(DUP_UNLINK) == 0
    got = json.loads(capsys.readouterr().out)["receipt"]
    assert (got["status"], got["completed_steps"]) == ("completed", list(steps))
    assert got["opaque_marker"] == pending.opaque_marker
    assert run(DUP_UNLINK) == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == got
