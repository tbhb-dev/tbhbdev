import json
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

import pytest
from unit.content import snapshot_cases as sc

from tbhbdev import cli
from tbhbdev.content import issue_snapshot as snap
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from pathlib import Path

_SCOPE = snap.SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
_ADDRESSES = [f"tbhb-dev/alpha#{n}" for n in range(1, 6)]


def _bootstrap(path: Path, titles: list[str]) -> snap.IssueSnapshotStore:
    store = snap.IssueSnapshotStore(path, _SCOPE)
    issues: list[object] = [sc.snap_issue(n, t) for n, t in enumerate(titles, 1)]
    store.bootstrap(sc.SnapClient(lambda _q, _v: sc.snap_repo(issues)))
    return store


def test_v1_paging_during_an_edit_returns_the_pinned_rows(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b", "c", "d", "e"])
    original = store.list_rows("issue")
    page1, cursor = store.page("issue", "alice", limit=2)
    assert cursor is not None
    assert cursor.startswith("snap:")
    repeated_page, _ = store.page("issue", "alice", limit=2)
    assert repeated_page == page1

    _bootstrap(tmp_path / "s.sqlite3", ["a", "EDITED", "c", "d", "e", "f"])
    assert len(store.list_rows("issue")) == 6

    rows = list(page1)
    while cursor is not None:
        page, cursor = store.page("issue", "alice", limit=2, cursor=cursor)
        rows.extend(page)
    assert rows == original
    assert [r["address"] for r in rows] == _ADDRESSES


def test_v2_token_is_refused_for_another_reader_or_query(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b", "c"])
    _, cursor = store.page("issue", "alice", limit=1)
    assert cursor is not None
    with pytest.raises(Refused, match="another reader"):
        store.page("issue", "bob", limit=1, cursor=cursor)
    with pytest.raises(Refused, match="another query"):
        store.page("repository", "alice", limit=1, cursor=cursor)
    with pytest.raises(Refused, match="another query"):
        store.page("issue", "alice", limit=2, cursor=cursor)


def test_unknown_snapshot_and_malformed_cursors_are_refused(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b", "c"])
    _, cursor = store.page("issue", "alice", limit=1)
    assert cursor is not None
    _, sid, query, who, offset = cursor.split(":")
    forged = f"snap:{'0' * 16}:{query}:{who}:{offset}"
    with pytest.raises(Refused, match="unknown snapshot"):
        store.page("issue", "alice", limit=1, cursor=forged)
    bad_cursors = (
        "",
        "page:1",
        f"other:{sid}:{query}:{who}:1",
        f"snap:{sid}:{query}:{who}:x",
    )
    for bad in bad_cursors:
        with pytest.raises(Refused, match="invalid snapshot cursor"):
            store.page("issue", "alice", limit=1, cursor=bad)


def test_page_refuses_without_a_published_snapshot_or_a_positive_limit(
    tmp_path: Path,
) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="no snapshot published"):
        store.page("issue", "alice", limit=1)
    with pytest.raises(Refused, match="limit"):
        store.page("issue", "alice", limit=0)


def _age(path: Path, seconds: int) -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "UPDATE snapshot_meta SET published_at = datetime('now', ?) || '+00:00'",
            (f"-{seconds} seconds",),
        )


def test_v1_offline_returns_the_last_snapshot_with_its_age(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b"])
    _age(tmp_path / "s.sqlite3", 90)
    result = store.run_snapshot(offline=True)
    assert [r["address"] for r in result.rows["issue"]] == _ADDRESSES[:2]
    assert 90 <= result.age_seconds < 120


def test_fresh_requires_an_authorized_client_and_resets_the_age(
    tmp_path: Path,
) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a"])
    _age(tmp_path / "s.sqlite3", 90)
    with pytest.raises(Refused, match="authorized"):
        store.run_snapshot()
    client = sc.SnapClient(lambda _q, _v: sc.snap_repo([sc.snap_issue(1, "new")]))
    result = store.run_snapshot(client)
    assert result.rows["issue"][0]["title"] == "new"
    assert result.age_seconds < 60


def test_offline_without_a_snapshot_is_refused(tmp_path: Path) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="no snapshot published"):
        store.run_snapshot(offline=True)


def test_v2_revoked_credential_is_refused_offline_and_fresh(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["a", "b", "c"])
    _, cursor = store.page("issue", "alice", limit=1)
    assert cursor is not None
    store.revoke_credential()
    with pytest.raises(Refused, match="credential revoked"):
        store.run_snapshot(offline=True)
    with pytest.raises(Refused, match="credential revoked"):
        store.list_rows("issue")
    with pytest.raises(Refused, match="credential revoked"):
        store.page("issue", "alice", limit=1, cursor=cursor)
    client = sc.SnapClient(lambda _q, _v: sc.snap_repo([sc.snap_issue(1, "x")]))
    with pytest.raises(Refused, match="credential revoked"):
        store.run_snapshot(client)
    reopened = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="credential revoked"):
        reopened.run_snapshot(offline=True)


def _seed_cli_snapshot(path: Path, titles: list[str]) -> None:
    store = snap.IssueSnapshotStore(
        path, snap.SnapshotScope("default", ("tbhb-dev/alpha",))
    )
    issues: list[object] = [sc.snap_issue(n, t) for n, t in enumerate(titles, 1)]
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
