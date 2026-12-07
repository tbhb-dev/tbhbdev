import json
import re
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_journal

if TYPE_CHECKING:
    from pathlib import Path

_ID = "12345678-1234-4234-8234-123456789abc"
_ADDRESS = "o/source#7"


class ExportGitHub:
    def __init__(self) -> None:
        self.issues: list[object] = [
            {
                "id": "issue-node",
                "number": 7,
                "title": "Issue title",
                "body": "Issue body",
                "state": "CLOSED",
                "updatedAt": "2026-01-01T00:00:00Z",
            }
        ]
        self.connections: dict[str, list[object]] = {
            "issues": self.issues,
            "issueFieldValues": [{"text": _ID, "field": {"name": "ID"}}],
            "comments": [{"id": "c1", "body": "Note", "updatedAt": "2026-01-02"}],
            "blockedBy": [{"number": 3, "repository": {"nameWithOwner": "o/x"}}],
            "timelineItems": [{"__typename": "ClosedEvent", "createdAt": "2026-01-03"}],
        }
        self.hidden: str | None = None

    def graphql(self, query: str, _variables: dict[str, object]) -> dict[str, object]:
        match = re.search(r"page: (\w+)\(", query)
        if match is None:
            return {"data": {"node": {"parent": None}}}
        field = match[1]
        root = "repository" if field == "issues" else "node"
        if field == self.hidden:
            return {"data": {root: None}}
        nodes = self.connections.get(field, [])
        page = {
            "nodes": nodes,
            "totalCount": len(nodes),
            "pageInfo": {"hasNextPage": False},
        }
        return {"data": {root: {"page": page}}}


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> ExportGitHub:
    api = ExportGitHub()
    monkeypatch.setattr("tbhbdev.content.issue_read.GitHubClient", lambda: api)
    return api


@pytest.fixture
def journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> issue_journal.IssueJournal:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    return issue_journal.IssueJournal(root=tmp_path / "journal")


def _receipt(journal: issue_journal.IssueJournal, address: str, origin: str) -> None:
    with journal.request(f"req-{address}", origin=origin):
        receipt = journal.reserve(f"digest-{address}", ["file"], address)
        journal.advance(receipt, "file", address)


def _export(capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, object]]:
    status = cli.main(["issue", "export", "--repo", "O/Source"])
    return status, json.loads(capsys.readouterr().out)


def test_issue_export_reports_origin_and_every_change_kind(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    status, result = _export(capsys)
    assert (status, result["complete"], result["watermarks"]) == (
        0,
        True,
        {"start": 2, "end": 2},
    )
    [issue] = result["issues"]
    assert issue | {"body": None} == {
        "address": _ADDRESS,
        "node_id": "issue-node",
        "id": _ID,
        "repo": "o/source",
        "title": "Issue title",
        "state": "closed",
        "type": None,
        "revisions": {"updated_at": "2026-01-01T00:00:00Z", "body_edited_at": None},
        "body": None,
        "fields": {"ID": _ID},
        "labels": [],
        "notes": github.connections["comments"],
        "edges": {
            "subIssues": [],
            "blockedBy": ["o/x#3"],
            "blocking": [],
            "relatesTo": [],
            "parent": None,
        },
        "transitions": github.connections["timelineItems"],
        "origin": "import:abc",
        "journal_revision": 1,
    }


def test_issue_export_marks_a_hidden_page_incomplete(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    github.hidden = "comments"
    status, result = _export(capsys)
    assert (status, result["complete"]) == (1, False)
    assert result["problems"] == ["o/source#7 comments: restricted or unavailable"]


@pytest.mark.usefixtures("github")
def test_issue_export_reports_an_unexplained_removal(
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _receipt(journal, _ADDRESS, "import:abc")
    _receipt(journal, "o/source#8", "filed:def")
    _receipt(journal, "o/elsewhere#1", "filed:ghi")
    status, result = _export(capsys)
    assert (status, result["removed"], result["complete"]) == (
        1,
        ["o/source#8"],
        False,
    )
    assert result["problems"] == ["o/source#8: removed without a recorded transfer"]


def test_issue_export_marks_writes_during_the_export_incomplete(
    github: ExportGitHub,
    journal: issue_journal.IssueJournal,
    capsys: pytest.CaptureFixture[str],
) -> None:
    original = github.graphql

    def write_during(query: str, variables: dict[str, object]) -> dict[str, object]:
        if "page: comments(" in query:
            _receipt(journal, "o/source#9", "filed:late")
        return original(query, variables)

    github.graphql = write_during  # type: ignore[method-assign]
    status, result = _export(capsys)
    assert (status, result["watermarks"]) == (1, {"start": 0, "end": 2})
    assert "journal advanced during export: 0 to 2" in result["problems"]
