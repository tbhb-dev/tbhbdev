import json
from unittest.mock import Mock

import pytest

from tbhbdev import cli

_ID = "12345678-1234-4234-8234-123456789abc"


class TransferGitHub:
    def __init__(self) -> None:
        self.repositories: dict[str, dict[str, object]] = {
            repo: {
                "full_name": f"o/{repo}",
                "owner": {"type": "Organization"},
                "visibility": "private",
            }
            for repo in ("source", "target")
        }
        self.audiences: dict[str, list[object]] = {
            "source": [{"id": "reader"}],
            "target": [{"id": "reader"}],
        }
        self.issue: dict[str, object] | None = {
            "id": "issue-node",
            "number": 7,
            "title": "Issue title",
            "body": "Issue body",
            "state": "OPEN",
            "updatedAt": "2026-01-01T00:00:00Z",
        }
        self.details: dict[str, object] = {
            "number": 7,
            "repository": {"nameWithOwner": "o/source"},
            "body": "Issue body",
            "milestone": {"title": "Milestone", "description": None},
        }
        self.connections: dict[str, list[object]] = {
            "issueFieldValues": [{"text": _ID, "field": {"name": "ID"}}],
            "comments": [{"id": "comment-node", "body": "Comment body"}],
            "labels": [{"name": "bug", "description": "Label description"}],
            "timelineItems": [
                {"previousTitle": "Old title", "currentTitle": "Issue title"}
            ],
        }
        self.edits: dict[str, list[object]] = {
            "issue-node": [{"diff": "Issue edit", "deletedAt": None}],
            "comment-node": [{"diff": "Comment edit", "deletedAt": None}],
        }
        self.scan = Mock()

    def rest(self, method: str, path: str) -> dict[str, object]:
        assert method == "GET"
        prefix = "/repos/o/"
        assert path.startswith(prefix)
        return self.repositories[path.removeprefix(prefix)]

    def graphql(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        if "issue(number:" in query:
            assert variables == {"owner": "o", "name": "source", "number": 7}
            return {"data": {"repository": {"issue": self.issue}}}
        if "page: collaborators(" in query:
            assert variables["owner"] == "o"
            return _page("repository", self.audiences[str(variables["name"])])
        if "page: userContentEdits(" in query:
            return _page("node", self.edits[str(variables["id"])])
        assert variables["id"] == "issue-node"
        for field, nodes in self.connections.items():
            if f"page: {field}(" in query:
                return _page("node", nodes)
        assert "nameWithOwner" in query
        return {"data": {"node": self.details}}


def _page(root: str, nodes: list[object]) -> dict[str, object]:
    page = {
        "nodes": nodes,
        "totalCount": len(nodes),
        "pageInfo": {"hasNextPage": False},
    }
    return {"data": {root: {"page": page}}}


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> TransferGitHub:
    api = TransferGitHub()
    monkeypatch.setattr("tbhbdev.content.issue_read.GitHubClient", lambda: api)
    monkeypatch.setattr("tbhbdev.content.issues.check_text", api.scan)
    return api


def _move(*, address: str = "O/Source#7", target: str = "O/Target") -> int:
    return cli.main(["issue", "move", address, "--repo", target, "--dry-run"])


def test_issue_move_rejects_an_unqualified_address(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _move(address="7") == 64
    assert "qualified address" in capsys.readouterr().err


@pytest.mark.parametrize("target", ["o/source", "other/target"])
def test_issue_move_requires_another_repository_in_the_same_org(
    target: str, github: TransferGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _move(target=target) == 1
    assert "different repository in the same organization" in capsys.readouterr().err
    github.scan.assert_not_called()


@pytest.mark.parametrize(
    ("milestone", "milestone_text"),
    [({"title": "Milestone", "description": None}, "Milestone\n"), (None, "")],
)
def test_issue_move_scans_open_issue_history(
    milestone: object,
    milestone_text: str,
    github: TransferGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.details["milestone"] = milestone
    assert _move() == 0
    assert json.loads(capsys.readouterr().out) == {
        "old_address": "o/source#7",
        "destination": "o/target",
        "id": _ID,
        "capability": "open-preflight-passed",
    }
    github.scan.assert_called_once_with(
        github,
        f"Issue title\nIssue body\n{_ID}\n{milestone_text}comment-node\nComment body\n"
        "bug\nLabel description\nOld title\nIssue title\nIssue edit\nComment edit",
        "issue history",
        "PRIVATE",
        repo="o/target",
    )


def test_issue_move_marks_closed_issue_capability_unverified(
    github: TransferGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    for metadata in github.repositories.values():
        metadata["visibility"] = "public"
    github.audiences.clear()
    assert github.issue is not None
    github.issue["state"] = "CLOSED"
    assert _move() == 0
    assert json.loads(capsys.readouterr().out)["capability"] == "closed-unverified"
    github.scan.assert_not_called()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("full_name", "o/another", "cannot confirm organization"),
        ("owner", {"type": "User"}, "cannot confirm organization"),
        ("visibility", "unknown", "cannot confirm organization"),
        ("visibility", "public", "incompatible visibility or audiences"),
    ],
)
def test_issue_move_validates_repository_metadata(
    field: str,
    value: object,
    message: str,
    github: TransferGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.repositories["target"][field] = value
    assert _move() == 1
    assert message in capsys.readouterr().err
    github.scan.assert_not_called()


@pytest.mark.parametrize(
    ("audience", "message"),
    [
        ([None], "cannot verify repository audience"),
        ([{}], "cannot verify repository audience"),
        ([{"id": "other-reader"}], "incompatible visibility or audiences"),
    ],
)
def test_issue_move_requires_verified_matching_audiences(
    audience: list[object],
    message: str,
    github: TransferGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.audiences["target"] = audience
    assert _move() == 1
    assert message in capsys.readouterr().err
    github.scan.assert_not_called()


def test_issue_move_refuses_a_missing_source(
    github: TransferGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.issue = None
    assert _move() == 1
    assert "cannot verify the source issue and its ID" in capsys.readouterr().err
    github.scan.assert_not_called()


@pytest.mark.parametrize(
    ("field", "value"),
    [("repository", {"nameWithOwner": "o/target"}), ("number", 8), ("body", None)],
)
def test_issue_move_verifies_the_source_address(
    field: str,
    value: object,
    github: TransferGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    github.details[field] = value
    assert _move() == 1
    assert "source address still names the issue" in capsys.readouterr().err
    github.scan.assert_not_called()


@pytest.mark.parametrize("edit", [None, {"deletedAt": "2026-01-01T00:00:00Z"}, {}])
def test_issue_move_refuses_incomplete_history(
    edit: object, github: TransferGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.edits["comment-node"] = [edit]
    assert _move() == 1
    assert "cannot scan incomplete issue history" in capsys.readouterr().err
    github.scan.assert_not_called()
