import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

import pytest
from unit.content import snapshot_cases as sc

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


def test_bootstrap_requests_and_stores_issue_type(tmp_path: Path) -> None:
    queries: list[str] = []

    def handler(q: str, _v: object) -> dict[str, object]:
        queries.append(q)
        return sc.snap_repo(
            [sc.snap_issue(1, "Typed", issue_type="Task"), sc.snap_issue(2, "Untyped")]
        )

    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    store.bootstrap(sc.SnapClient(handler))
    assert any("issueType { name }" in q for q in queries)
    rows = store.list_rows("issue")
    assert [r["type"] for r in rows] == ["Task", None]
