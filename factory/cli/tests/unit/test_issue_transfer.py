import json
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from unit.content import snapshot_cases as sc

from tbhbdev import cli
from tbhbdev.content import issue_snapshot as snap

if TYPE_CHECKING:
    from pathlib import Path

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


def _seed_cli_snapshot(
    path: Path, titles: list[str], *, types: list[str | None] | None = None
) -> None:
    store = snap.IssueSnapshotStore(
        path, snap.SnapshotScope("default", ("tbhb-dev/alpha",))
    )
    issue_types = types or [None] * len(titles)
    issues: list[object] = [
        sc.snap_issue(n, t, issue_type=it)
        for n, (t, it) in enumerate(zip(titles, issue_types, strict=True), 1)
    ]
    store.bootstrap(sc.SnapClient(lambda _q, _v: sc.snap_repo(issues)))


def _fake_live_graphql(
    _client: object, query: str, _variables: object
) -> dict[str, object]:
    node = {
        "id": "ISSUE_1",
        "number": 1,
        "title": "Live issue",
        "state": "OPEN",
        "body": "",
        "issueType": {"name": "Task"},
        "updatedAt": "2026-12-06T12:00:00Z",
        "lastEditedAt": None,
    }
    empty: dict[str, object] = {
        "nodes": [],
        "totalCount": 0,
        "pageInfo": {"hasNextPage": False, "endCursor": None},
    }
    if "issue(number:" in query:
        return {"data": {"repository": {"issue": node}}}
    if "page: issues(" in query:
        return {
            "data": {
                "repository": {"page": {**empty, "nodes": [node], "totalCount": 1}}
            }
        }
    if "page: issueFieldValues(" in query:
        field = {
            "field": {"name": "ID"},
            "text": "00000000-0000-4000-8000-000000000001",
        }
        return {
            "data": {"node": {"page": {**empty, "nodes": [field], "totalCount": 1}}}
        }
    return {"data": {"node": {"page": empty}}}


@pytest.mark.parametrize("flag", ["--offline", "--snapshot", "--fresh"])
def test_view_and_list_accept_each_freshness_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flag: str,
) -> None:
    db = tmp_path / "snap.sqlite3"
    _seed_cli_snapshot(db, ["Alpha one", "Alpha two"])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))
    monkeypatch.setattr(
        "tbhbdev.content.issue_client.GitHubClient.graphql", _fake_live_graphql
    )

    assert cli.main(["issue", "view", "tbhb-dev/alpha#1", flag, "--json"]) == 0
    view_out = json.loads(capsys.readouterr().out)
    assert view_out["issue"]["address"] == "tbhb-dev/alpha#1"

    assert cli.main(["issue", "list", "--repo", "tbhb-dev/alpha", flag, "--json"]) == 0
    list_out = json.loads(capsys.readouterr().out)
    assert len(list_out["issues"]) >= 1


@pytest.mark.parametrize(
    ("verb", "target"),
    [("view", ["tbhb-dev/alpha#1"]), ("list", ["--repo", "tbhb-dev/alpha"])],
)
@pytest.mark.parametrize(
    ("first", "second"),
    [("--offline", "--snapshot"), ("--offline", "--fresh"), ("--snapshot", "--fresh")],
)
def test_view_and_list_reject_two_freshness_flags_together(
    capsys: pytest.CaptureFixture[str],
    verb: str,
    target: list[str],
    first: str,
    second: str,
) -> None:
    assert cli.main(["issue", verb, *target, first, second]) == 64
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "not allowed with argument" in captured.err


def test_list_pages_with_snap_cursor_returning_pinned_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snap.sqlite3"
    _seed_cli_snapshot(db, ["First", "Second", "Third"])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))

    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "tbhb-dev/alpha",
                "--snapshot",
                "--limit",
                "2",
                "--json",
            ]
        )
        == 0
    )
    page1 = json.loads(capsys.readouterr().out)
    assert [row["title"] for row in page1["issues"]] == ["First", "Second"]
    cursor = page1["next_cursor"]
    assert isinstance(cursor, str)
    assert cursor.startswith("snap:")

    _seed_cli_snapshot(db, ["Edited", "Second", "EditedThird", "Fourth"])

    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "tbhb-dev/alpha",
                "--limit",
                "2",
                "--cursor",
                cursor,
                "--json",
            ]
        )
        == 0
    )
    page2 = json.loads(capsys.readouterr().out)
    assert [row["title"] for row in page2["issues"]] == ["Third"]
    assert page2["next_cursor"] is None


def test_list_rejects_fresh_with_snap_cursor(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["issue", "list", "--fresh", "--cursor", "snap:abc"]) == 64
    assert "snapshot cursor cannot be used with --fresh" in capsys.readouterr().err


def test_offline_list_resolves_local_github_origin_without_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snap.sqlite3"
    _seed_cli_snapshot(db, ["Alpha one"])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))
    monkeypatch.setattr(
        "tbhbdev.content.issue_read_snapshot.git",
        lambda *_a, **_kw: (0, "git@github.com:tbhb-dev/alpha.git"),
    )

    def _fail(*_a: object, **_kw: object) -> object:
        msg = "GitHub should not be called"
        raise AssertionError(msg)

    monkeypatch.setattr("tbhbdev.content.issue_client.GitHubClient.graphql", _fail)
    monkeypatch.setattr("tbhbdev.pull_request.close.gh", _fail)

    assert cli.main(["issue", "list", "--offline", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [row["title"] for row in out["issues"]] == ["Alpha one"]

    monkeypatch.setattr(
        "tbhbdev.content.issue_read_snapshot.git",
        lambda *_a, **_kw: (0, "https://gitlab.com/tbhb-dev/alpha.git"),
    )
    assert cli.main(["issue", "list", "--offline", "--json"]) == 2
    assert "supply --repo" in capsys.readouterr().err


def test_snapshot_type_filter_and_legacy_missing_type_diagnostic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snap.sqlite3"
    _seed_cli_snapshot(db, ["Task issue", "Untyped issue"], types=["Task", None])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))

    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "tbhb-dev/alpha",
                "--offline",
                "--type",
                "Task",
                "--json",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert [row["title"] for row in out["issues"]] == ["Task issue"]

    with closing(sqlite3.connect(db)) as conn, conn:
        key = ("issue", "tbhb-dev/alpha#2")
        raw = conn.execute(
            "SELECT row_json FROM snapshot_rows WHERE kind = ? AND row_key = ?", key
        ).fetchone()
        assert raw is not None
        legacy = json.loads(raw[0])
        legacy.pop("type")
        conn.execute(
            "UPDATE snapshot_rows SET row_json = ? WHERE kind = ? AND row_key = ?",
            (json.dumps(legacy), *key),
        )

    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "tbhb-dev/alpha",
                "--offline",
                "--type",
                "Task",
                "--json",
            ]
        )
        == 1
    )
    assert "refresh the snapshot" in capsys.readouterr().err
    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "tbhb-dev/alpha",
                "--offline",
                "--state",
                "open",
                "--json",
            ]
        )
        == 0
    )
    assert len(json.loads(capsys.readouterr().out)["issues"]) == 2


def test_list_rejects_snap_cursor_with_filter_before_reading_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "snap.sqlite3"
    _seed_cli_snapshot(db, ["First", "Second"])
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db))

    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "tbhb-dev/alpha",
                "--snapshot",
                "--limit",
                "1",
                "--json",
            ]
        )
        == 0
    )
    cursor = json.loads(capsys.readouterr().out)["next_cursor"]
    assert isinstance(cursor, str)
    assert cursor.startswith("snap:")

    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(tmp_path / "missing.sqlite3"))
    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "tbhb-dev/alpha",
                "--cursor",
                cursor,
                "--state",
                "open",
                "--json",
            ]
        )
        == 64
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "snapshot cursor cannot be used with list filters" in captured.err
