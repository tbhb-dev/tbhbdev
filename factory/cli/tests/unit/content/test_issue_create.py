import subprocess
from dataclasses import replace
from unittest.mock import Mock, call
lazy from pathlib import Path

import pytest

from tbhbdev.content import issue_create, issue_journal
from tbhbdev.content.issue_client import Client, IssueRef
from tbhbdev.content_model import Json, Refused

REPO = "example/demo"
REF = IssueRef("example", "demo", 7)
CREATED: Json = {"number": 7, "node_id": "ISSUE"}


def page(nodes: list[object], *, next_page: bool = False) -> Json:
    issues = {
        "nodes": nodes,
        "pageInfo": {"hasNextPage": next_page, "endCursor": "next"},
    }
    return {"data": {"repository": {"nameWithOwner": REPO, "issues": issues}}}


@pytest.mark.parametrize(
    ("case", "refusal"),
    [
        ("found", ""),
        ("rejected", ""),
        ("empty", "keep the request"),
        ("post-error", "keep the request"),
        ("invalid-post", "keep the request"),
        ("conflict", "conflicting issue"),
        ("pr", "conflicting issue"),
        ("duplicate", "duplicate markers"),
        ("partial", "incomplete issue"),
        ("null-node", "incomplete issue"),
        ("query-error", "could not read all issues"),
        ("repository", "could not read all issues"),
        ("missing-page", "could not read all issues"),
        ("repeated-cursor", "could not read all issues"),
        ("verify-error", "could not read the matched issue"),
    ],
)
def test_create_recovery(
    case: str, refusal: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    journal = issue_journal.IssueJournal(root=tmp_path / "journal")
    client = Mock(spec=Client)
    payload: Json = {"body": "Body"}
    request = (client, REPO, payload, "test")
    project = (None, None)
    initial: Json | Exception = TimeoutError()
    error: type[Exception] = TimeoutError
    if case in {"rejected", "post-error"}:
        error = subprocess.CalledProcessError
        stderr = "gh: Validation Failed (HTTP 422)\n" if case == "rejected" else ""
        initial = subprocess.CalledProcessError(1, "gh", stderr=stderr)
    if case == "invalid-post":
        error, initial = Refused, {"number": 0}
    client.rest.side_effect = [initial]
    with journal.request("lost"), pytest.raises(error):
        issue_create.create_issue(request, project)
    receipt = journal.receipt("lost")
    assert receipt is not None
    body = f"Body\n\n<!-- tbhbdev-issue:{receipt.opaque_marker} -->"
    post = call("POST", f"/repos/{REPO}/issues", {"body": body})
    assert client.rest.call_args_list == [post]

    candidate = {**CREATED, "body": body}
    first_page = page([{**candidate, "body": f"{body} suffix"}], next_page=True)
    after = {
        "conflict": {**candidate, "node_id": "OTHER"},
        "pr": {**candidate, "pull_request": {}},
        "verify-error": TimeoutError(),
        "rejected": CREATED,
    }.get(case, candidate)
    client.rest.side_effect = [after]
    next_page = {
        "empty": page([]),
        "rejected": page([]),
        "post-error": page([]),
        "invalid-post": page([]),
        "duplicate": page([candidate, {**candidate, "number": 8}]),
        "partial": page([candidate, {}]),
        "null-node": page([None]),
        "query-error": TimeoutError(),
        "repository": {"data": {}},
        "missing-page": {"data": {"repository": {"nameWithOwner": REPO, "issues": {}}}},
        "repeated-cursor": page([], next_page=True),
    }.get(case, page([candidate]))
    client.graphql.side_effect = [first_page, next_page]
    journal = issue_journal.IssueJournal(root=journal.root)
    with journal.request("lost"):
        if refusal:
            with pytest.raises(Refused, match=refusal):
                issue_create.create_issue(request, project)
        else:
            assert issue_create.create_issue(request, project) == REF
            assert issue_create.create_issue(request, project) == REF

    receipt = journal.receipt("lost")
    assert receipt is not None
    assert receipt.issue_id == (None if refusal else REF.issue_id)
    for entry in client.graphql.call_args_list:
        query, variables = entry.args
        assert "states: [OPEN, CLOSED]" in query
        assert (variables["owner"], variables["name"]) == ("example", "demo")
    assert [entry.args[1]["cursor"] for entry in client.graphql.call_args_list] == [
        None,
        "next",
    ]
    posts = [entry for entry in client.rest.call_args_list if entry.args[0] == "POST"]
    assert posts == ([post, post] if case == "rejected" else [post])


@pytest.mark.parametrize(
    ("save", "message"),
    [(False, "could not confirm"), (True, "conflicting reserved issue ID")],
)
def test_create_refuses_conflicting_receipt(
    *, save: bool, message: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    journal = issue_journal.IssueJournal(root=tmp_path / "journal")
    client = Mock(spec=Client)
    client.rest.return_value = CREATED
    payload: Json = {"body": "Body"}
    request = (client, REPO, payload, "test")

    def advance(
        receipt: issue_journal.IssueReceipt, _step: str, _issue_id: str
    ) -> issue_journal.IssueReceipt:
        return replace(
            receipt, issue_id="example/other#7", completed_steps=("create_issue",)
        )

    with journal.request("lost"):
        if save:
            issue_create.create_issue(request, (None, None))
            receipt = journal.receipt("lost")
            assert receipt is not None
            monkeypatch.setattr(
                journal, "reserve", Mock(return_value=advance(receipt, "", ""))
            )
        else:
            monkeypatch.setattr(journal, "advance", advance)
        with pytest.raises(issue_journal.JournalConflict, match=message):
            issue_create.create_issue(request, (None, None))
    assert client.rest.call_count == 1
