import json
from dataclasses import dataclass
from unittest.mock import Mock
lazy from pathlib import Path

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_snapshot as snap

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


SNAP_REPO = "example/demo"


@dataclass
class SnapFake:
    """Two issues, the first with two Work items on separate pages."""

    buffered: list[snap.Change]
    edit_on_page: dict[str, object] | None = None
    broken: tuple[str, int, int] | None = None

    def issues(self, repo: str, page: int) -> list[dict[str, object]]:
        if self.edit_on_page is not None:
            self.buffered.append(snap.Change(repo, 1, self.edit_on_page))
        stored: list[dict[str, object]] = [
            {"number": 1, "title": "old"},
            {"number": 2, "title": "two"},
        ]
        return stored if page == 1 else []

    def work_items(self, repo: str, issue: int, page: int) -> list[dict[str, object]]:
        if self.broken == (repo, issue, page):
            message = "page failed"
            raise RuntimeError(message)
        if issue != 1 or page > 2:
            return []
        return [{"number": page, "title": f"item {page}"}]


def store(
    tmp_path: Path, credential: str = "token", access: tuple[str, ...] = (SNAP_REPO,)
) -> snap.Snapshot:
    return snap.Snapshot(tmp_path / "snap.db", snap.scope_key(credential, access))


def test_edit_during_bootstrap_is_published(tmp_path: Path) -> None:
    buffered: list[snap.Change] = []
    source = SnapFake(buffered, edit_on_page={"number": 1, "title": "new"})
    db = store(tmp_path)

    db.bootstrap(source, [SNAP_REPO], buffered)

    assert db.issues(SNAP_REPO)[1]["title"] == "new"
    assert db.issues(SNAP_REPO)[2]["title"] == "two"
    assert [item["title"] for item in db.work_items(SNAP_REPO, 1)] == [
        "item 1",
        "item 2",
    ]


def test_buffered_delete_removes_the_issue_and_its_work_items(tmp_path: Path) -> None:
    db = store(tmp_path)

    db.bootstrap(SnapFake([]), [SNAP_REPO], [snap.Change(SNAP_REPO, 1, None)])

    assert list(db.issues(SNAP_REPO)) == [2]
    assert db.work_items(SNAP_REPO, 1) == []


def test_failed_nested_page_publishes_nothing(tmp_path: Path) -> None:
    db = store(tmp_path)
    db.bootstrap(SnapFake([]), [SNAP_REPO], [])
    failing = SnapFake([], broken=(SNAP_REPO, 1, 2))

    with pytest.raises(RuntimeError, match="page failed"):
        db.bootstrap(
            failing,
            [SNAP_REPO],
            [snap.Change(SNAP_REPO, 2, {"number": 2, "title": "x"})],
        )

    assert db.issues(SNAP_REPO)[2]["title"] == "two"
    assert len(db.work_items(SNAP_REPO, 1)) == 2


def test_failed_first_bootstrap_leaves_the_store_empty(tmp_path: Path) -> None:
    db = store(tmp_path)

    with pytest.raises(RuntimeError, match="page failed"):
        db.bootstrap(SnapFake([], broken=(SNAP_REPO, 1, 1)), [SNAP_REPO], [])

    assert db.issues(SNAP_REPO) == {}


def test_another_access_set_does_not_see_the_rows(tmp_path: Path) -> None:
    store(tmp_path).bootstrap(SnapFake([]), [SNAP_REPO], [])

    assert store(tmp_path, access=(SNAP_REPO, "example/other")).issues(SNAP_REPO) == {}
    assert store(tmp_path, credential="other").issues(SNAP_REPO) == {}
    assert set(store(tmp_path).issues(SNAP_REPO)) == {1, 2}


def test_scope_key_ignores_access_order() -> None:
    assert snap.scope_key("t", ["b", "a"]) == snap.scope_key("t", ("a", "b", "a"))
