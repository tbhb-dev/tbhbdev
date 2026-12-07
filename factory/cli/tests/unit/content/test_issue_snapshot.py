import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from subprocess import SubprocessError
from typing import TYPE_CHECKING, override
from unittest.mock import Mock

import pytest
from unit.content import snapshot_cases as sc

from tbhbdev.content import issue_snapshot as snap
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.content_model import Json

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


def test_graph_links_are_hydrated_across_nested_pages(tmp_path: Path) -> None:
    def link(num: int) -> dict[str, object]:
        return {"number": num, "repository": {"nameWithOwner": "tbhb-dev/Alpha"}}

    issue = sc.snap_issue(1, "a") | {
        "parent": link(9),
        "subIssues": sc.sp([link(3)]),
        "blockedBy": sc.sp([link(5)], "B1"),
    }

    def respond(query: str, _vars: dict[str, object]) -> dict[str, object]:
        if "repository(" in query:
            return sc.snap_repo([issue])
        return {"data": {"node": {"blockedBy": sc.sp([link(4)])}}}

    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    store.bootstrap(sc.SnapClient(respond))
    graph = store.list_rows("issue")[0]["graph"]
    assert graph == {
        "parent": "tbhb-dev/alpha#9",
        "sub_issues": ["tbhb-dev/alpha#3"],
        "blocked_by": ["tbhb-dev/alpha#4", "tbhb-dev/alpha#5"],
        "blocking": [],
        "relates_to": [],
    }


class RefreshClient(sc.SnapClient):
    remaining = 5000

    @override
    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert (method, path, payload) == ("GET", "/rate_limit", None)
        return {"resources": {"graphql": {"remaining": self.remaining}}}


def _event(seq: int, delivery: str, kind: str) -> Json:
    return {
        "seq": seq,
        "provider": "github",
        "delivery": delivery,
        "event": kind,
        "received_at": datetime.now(UTC).isoformat(),
        "payload": {"title": "Old"},
    }


def test_event_refresh_matches_full_read_after_a_gap_and_work_removal(
    tmp_path: Path,
) -> None:
    parent, child = sc.snap_issue(1, "Old"), sc.snap_issue(2, "Child")
    items: list[object] = [{"id": "ITEM", "content": child, "fieldValues": sc.sp([])}]
    repo = {"nameWithOwner": "tbhb-dev/alpha"}

    def read(query: str, _variables: Json) -> Json:
        data: Json = {"rateLimit": {"remaining": 4990}, "node": {"items": sc.sp(items)}}
        if "repository(" in query:
            data["repository"] = {"issues": sc.sp([parent, child])}
        return {"data": data}

    api = RefreshClient(read)
    store = snap.IssueSnapshotStore(tmp_path / "events.db", _SCOPE)
    pages: dict[int, Json] = {}

    def events(after: int) -> Json:
        return pages.get(after, {"last_seq": after, "events": []})

    store.refresh_events(api, events, work_project="WORK")
    assert len(store.list_rows("work_item")) == 1
    parent.update(title="Current", subIssues=sc.sp([{"number": 2, "repository": repo}]))
    child["parent"] = {"number": 1, "repository": repo}
    items.clear()
    pages[0] = {
        "last_seq": 5,
        "gap": {"from": 1, "to": 2},
        "events": [
            _event(3, "new", "projects_v2_item"),
            _event(4, "old", "sub_issues"),
            _event(5, "new", "projects_v2_item"),
        ],
    }
    store.refresh_events(api, events, work_project="WORK")
    full = snap.IssueSnapshotStore(tmp_path / "full.db", _SCOPE)
    full.bootstrap(api, work_project="WORK")
    assert store.run_snapshot(offline=True).rows == full.run_snapshot(offline=True).rows
    assert len(store.list_rows("issue")) == 2
    assert store.list_rows("work_item") == []
    pages[5] = {"last_seq": 6, "events": [_event(6, "old", "sub_issues")]}
    budget_check = RefreshClient(Mock(side_effect=AssertionError))
    store.refresh_events(budget_check, events, work_project="WORK")
    stale = _event(7, "old", "sub_issues") | {"received_at": "2000-01-01T00:00:00Z"}
    pages[6] = {"last_seq": 7, "events": [stale]}
    with pytest.raises(AssertionError):
        store.refresh_events(budget_check, events, work_project="WORK")
    store.refresh_events(api, events, work_project="WORK")
    with closing(sqlite3.connect(store.db_path)) as conn, conn:
        conn.execute("UPDATE snapshot_event_position SET compared_on = '2000-01-01'")
    parent["title"] = "Nightly edit"
    store.refresh_events(api, events, work_project="WORK")
    assert store.list_rows("issue")[0]["title"] == "Nightly edit"


def test_throttled_refresh_keeps_rows_and_cursor(tmp_path: Path) -> None:
    store = _bootstrap(tmp_path / "s.sqlite3", ["Old"])

    def throttle(_query: str, _variables: Json) -> Json:
        api.remaining = 1
        msg = "HTTP 429"
        raise SubprocessError(msg)

    read = Mock(side_effect=throttle)
    api = RefreshClient(read)
    pages: dict[int, Json] = {
        0: {"last_seq": 2, "events": [_event(2, "update", "issues")]},
        2: {"last_seq": 2, "events": []},
    }
    events = Mock(side_effect=pages.__getitem__)
    for _ in range(2):
        with pytest.raises(Refused, match="reserve"):
            store.refresh_events(api, events)
    assert read.call_count == 1
    assert [call.args[0] for call in events.call_args_list] == [0, 2, 0, 2]
    assert store.list_rows("issue")[0]["title"] == "Old"
