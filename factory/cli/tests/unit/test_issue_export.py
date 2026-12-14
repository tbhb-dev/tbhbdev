import argparse
import json
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import httpx2
import pytest

from tbhbdev import cli
from tbhbdev.content.issue import read_snapshot as reads
from tbhbdev.content.issue import snapshot as snap
from tbhbdev.content.model import Refused
from tbhbdev.testing.fakes import snapshot_graphql as sc

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

FAKE = "fake-read-value"  # Stub credential.
_SCOPE = snap.SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))


def _world(titles: dict[int, str], items: list[str]) -> sc.SnapClient:
    status = sc.sp([{"name": "Todo", "field": {"name": "Status"}}])
    nodes = {i: {"id": i, "fieldValues": status} for i in items}

    def handle(query: str, variables: dict[str, object]) -> dict[str, object]:
        if "issue(number" in query:
            number = int(str(variables["number"]))
            found = sc.snap_issue(number, titles[number]) if number in titles else None
            return {"data": {"repository": {"issue": found}}}
        if "$item" in query:
            return {"data": {"node": nodes.get(str(variables["item"]))}}
        if "repository(" in query:
            return sc.snap_repo([sc.snap_issue(n, t) for n, t in titles.items()])
        project = {"id": "PVT_WORK", "items": sc.sp(list(nodes.values()))}
        return {"data": {"node": project}}

    return sc.SnapClient(handle)


def _work_store(path: Path, world: sc.SnapClient) -> snap.IssueSnapshotStore:
    store = snap.IssueSnapshotStore(path, _SCOPE)
    store.bootstrap(world, work_project="PVT_WORK")
    return store


def test_v1_refresh_matches_a_full_read_after_dropped_repeated_reordered_hints(
    tmp_path: Path,
) -> None:
    store = _work_store(tmp_path / "s.sqlite3", _world({1: "a", 2: "b"}, ["I1", "I2"]))
    after = _world({1: "edited", 2: "b"}, ["I1"])
    deliveries = [
        reads.Delivery("d3", "work_item", "I2"),
        reads.Delivery("d2", "issue", "tbhb-dev/alpha#1"),
        reads.Delivery("d3", "work_item", "I2"),
        reads.Delivery("d2", "issue", "tbhb-dev/Alpha#1"),
    ]
    reads.refresh_events(store, after, deliveries, 7)
    full = _work_store(tmp_path / "full.sqlite3", after)
    for kind in ("issue", "work_item"):
        assert store.list_rows(kind) == full.list_rows(kind)
    assert [r["item_id"] for r in store.list_rows("work_item")] == ["I1"]
    assert store.event_cursor() == 7
    with pytest.raises(Refused, match="access set"):
        reads.refresh_events(store, after, [reads.Delivery("d4", "issue", "x/y#1")], 9)


def test_v2_failed_fetch_keeps_rows_and_cursor(tmp_path: Path) -> None:
    store = _work_store(tmp_path / "s.sqlite3", _world({1: "a"}, ["I1"]))
    reads.refresh_events(store, _world({1: "a"}, ["I1"]), [], 3)
    rows = [store.list_rows(k) for k in ("issue", "work_item")]
    world = _world({1: "edited"}, [])

    def fail(query: str, variables: dict[str, object]) -> dict[str, object]:
        if "$item" in query:
            raise RuntimeError
        return world.graphql(query, variables)

    deliveries = [
        reads.Delivery("d1", "issue", "tbhb-dev/alpha#1"),
        reads.Delivery("d2", "work_item", "I1"),
    ]
    with pytest.raises(Refused, match="I1"):
        reads.refresh_events(store, sc.SnapClient(fail), deliveries, 9)
    assert [store.list_rows(k) for k in ("issue", "work_item")] == rows
    assert store.event_cursor() == 3


def test_v3_list_with_the_gateway_configured_refreshes_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.sqlite3"
    _work_store(path, _world({1: "a"}, []))
    ops = _gateway_env(monkeypatch, path)
    hints = [
        {"delivery_id": "w", "payload": {"projects_v2_item": {"node_id": "I9"}}},
        {"seq": 3, "payload": {"projects_v2_item": {"node_id": 5}}},
        {"seq": 2},
    ]
    events = [_issue_event(4, "tbhb-dev/alpha", 1), *hints]
    seen = _pages(monkeypatch, {0: {"events": events, "last_seq": 4}})
    monkeypatch.setattr(reads, "GitHubClient", lambda: _world({1: "edited"}, []))
    assert _list(ops) == 0
    assert [r["title"] for r in cast("Mock", ops.emit).call_args[0][2]] == ["edited"]
    assert seen == [0, 4]
    monkeypatch.setattr(httpx2, "get", Mock(side_effect=httpx2.ConnectError("down")))
    with pytest.raises(Refused, match="gateway read failed"):
        _list(ops)


def test_v4_refresh_refuses_a_bad_address_and_an_unpublished_store(
    tmp_path: Path,
) -> None:
    world = _world({}, [])
    with pytest.raises(Refused, match="invalid issue address"):
        reads.fetch_issue(world, "no-number")
    store = snap.IssueSnapshotStore(tmp_path / "empty.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="no snapshot published"):
        store.apply_refresh({}, {}, 1)


def _gateway_env(monkeypatch: pytest.MonkeyPatch, path: Path) -> reads.SnapshotReadOps:
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(path))
    monkeypatch.setenv("TBHBDEV_SNAPSHOT_CREDENTIAL", "app-cred-1")
    monkeypatch.setenv("TBHBDEV_EVENT_GATEWAY", "http://gateway.example/")
    monkeypatch.setenv("TBHBDEV_EVENT_GATEWAY_TOKEN", FAKE)
    unused = Mock()
    return reads.SnapshotReadOps(str, unused, unused, unused, Mock(return_value=0))


def _list(ops: reads.SnapshotReadOps, *, offline: bool = False) -> int:
    args = argparse.Namespace(
        repo=["tbhb-dev/alpha"], include=None, limit=None, cursor=0, offline=offline
    )
    return reads.run_snapshot_read(args, {}, None, ops)


def _pages(
    monkeypatch: pytest.MonkeyPatch, pages: dict[int, dict[str, object]]
) -> list[int]:
    seen: list[int] = []

    def get(
        url: str, params: dict[str, int], headers: dict[str, str], timeout: float
    ) -> httpx2.Response:
        assert (headers, timeout > 0) == ({"Authorization": f"Bearer {FAKE}"}, True)
        seen.append(params["after"])
        page = pages.get(params["after"], {"events": [], "last_seq": params["after"]})
        return httpx2.Response(200, json=page, request=httpx2.Request("GET", url))

    monkeypatch.setattr(httpx2, "get", get)
    return seen


def _issue_event(
    seq: int, repo: str, number: int, issue_type: str | None = None
) -> dict[str, object]:
    issue = {"number": number, "type": {"name": issue_type} if issue_type else None}
    payload = {"issue": issue, "repository": {"full_name": repo}}
    return {"seq": seq, "payload": payload}


def test_v5_explicit_offline_list_never_contacts_the_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.sqlite3"
    _work_store(path, _world({1: "a"}, []))
    ops = _gateway_env(monkeypatch, path)
    contacted: list[object] = []

    def down(*a: object, **_k: object) -> httpx2.Response:
        contacted.append(a)
        msg = "down"
        raise httpx2.ConnectError(msg)

    monkeypatch.setattr(httpx2, "get", down)
    monkeypatch.setattr(reads, "GitHubClient", lambda: contacted.append("gh"))
    assert _list(ops, offline=True) == 0
    assert [r["title"] for r in cast("Mock", ops.emit).call_args[0][2]] == ["a"]
    assert contacted == []
    with pytest.raises(Refused, match="gateway read failed"):
        _list(ops)
    assert ("http://gateway.example/v1/events",) in contacted


def test_v6_unrelated_page_advances_the_cursor_and_mixed_pages_fetch_in_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.sqlite3"
    store = _work_store(path, _world({1: "a"}, []))
    ops = _gateway_env(monkeypatch, path)
    fetched: list[object] = []
    world = _world({1: "edited"}, [])

    def record(query: str, variables: dict[str, object]) -> dict[str, object]:
        fetched.append(variables)
        return world.graphql(query, variables)

    monkeypatch.setattr(reads, "GitHubClient", lambda: sc.SnapClient(record))
    seen = _pages(
        monkeypatch,
        {
            0: {"events": [_issue_event(1, "other/repo", 5)], "last_seq": 1},
            1: {
                "events": [
                    _issue_event(2, "other/repo", 6),
                    _issue_event(3, "TBHB-dev/Alpha", 1),
                ],
                "last_seq": 3,
            },
        },
    )
    assert _list(ops) == 0
    assert seen == [0, 1, 3]
    assert [v["number"] for v in cast("list[dict[str, int]]", fetched)] == [1]
    assert [r["title"] for r in store.list_rows("issue")] == ["edited"]
    assert store.event_cursor() == 3


def test_v7_gap_refuses_and_keeps_the_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.sqlite3"
    store = _work_store(path, _world({1: "a"}, []))
    reads.refresh_events(store, _world({1: "a"}, []), [], 2)
    rows = store.list_rows("issue")
    ops = _gateway_env(monkeypatch, path)
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    world = _world({1: "a"}, [])
    monkeypatch.setattr(reads, "GitHubClient", lambda: world)
    gap, late = {"from": 3, "to": 9}, _issue_event(10, "tbhb-dev/alpha", 1)
    page = {"gap": gap, "events": [late], "last_seq": 10}

    def keeps(pages: dict[int, dict[str, object]], run: Callable[[], object]) -> None:
        _pages(monkeypatch, pages)
        with pytest.raises(Refused, match=r"3 through 9.*resynchronization"):
            run()
        assert (store.list_rows("issue"), store.event_cursor()) == (rows, 2)

    empty = {2: {**page, "events": [], "last_seq": 9}}
    keeps({2: page}, lambda: _list(ops))
    cast("Mock", ops.emit).assert_not_called()
    keeps(empty, lambda: _list(ops))


@pytest.mark.parametrize("issue_type", [None, "Plan"], ids=["untyped", "enabled-plan"])
def test_issue_refresh_applies_gateway_events_and_reports_cursor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    issue_type: str | None,
) -> None:
    path = tmp_path / "s.sqlite3"
    store = _work_store(path, _world({1: "original"}, []))
    _gateway_env(monkeypatch, path)
    if issue_type == "Plan":
        monkeypatch.setenv("TBHBDEV_PLAN_SNAPSHOT_EVENTS", "1")
    monkeypatch.setattr(reads, "GitHubClient", lambda: _world({1: "edited"}, []))
    event = _issue_event(1, "tbhb-dev/alpha", 1, issue_type)
    seen = _pages(
        monkeypatch,
        {0: {"events": [event], "last_seq": 1}},
    )
    argv = ["issue", "refresh", "--repo", "tbhb-dev/alpha"]
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == {"cursor": 1}
    assert seen == [0, 1]
    assert store.event_cursor() == 1
    assert [r["title"] for r in store.list_rows("issue")] == ["edited"]

    monkeypatch.delenv("TBHBDEV_EVENT_GATEWAY")
    assert cli.main(argv) == 1
    assert "TBHBDEV_EVENT_GATEWAY must name" in capsys.readouterr().err
    assert store.event_cursor() == 1


def test_snapshot_cursor_pins_rows_and_refuses_other_readers_or_queries(
    tmp_path: Path,
) -> None:
    store = _work_store(tmp_path / "s.sqlite3", _world({1: "a", 2: "b"}, []))
    original = store.list_rows("issue")
    first, cursor = store.page("issue", "alice", limit=1)
    assert cursor is not None
    _, sid, query, reader, offset = cursor.split(":")
    for token, who, limit, message in [
        (cursor, "bob", 1, "another reader"),
        (cursor, "alice", 2, "another query"),
        (f"snap:{sid}:{query}:{reader}:x", "alice", 1, "invalid snapshot cursor"),
        (
            f"other:{sid}:{query}:{reader}:{offset}",
            "alice",
            1,
            "invalid snapshot cursor",
        ),
        (f"snap:{'0' * 16}:{query}:{reader}:{offset}", "alice", 1, "unknown snapshot"),
    ]:
        with pytest.raises(Refused, match=message):
            store.page("issue", who, limit=limit, cursor=token)

    store.bootstrap(_world({1: "edited"}, []))
    last, end = store.page("issue", "alice", limit=1, cursor=cursor)
    assert first + last == original
    assert end is None
    assert [row["title"] for row in store.list_rows("issue")] == ["edited"]


def test_snapshot_reads_require_a_published_snapshot_or_an_authorized_client(
    tmp_path: Path,
) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "s.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="no snapshot published"):
        store.page("issue", "alice", limit=1)
    with pytest.raises(Refused, match="no snapshot published"):
        store.run_snapshot(offline=True)
    with pytest.raises(Refused, match="limit"):
        store.page("issue", "alice", limit=0)
    with pytest.raises(Refused, match="authorized client"):
        store.run_snapshot()

    checkpoint = Mock(return_value=7)
    fresh = store.run_snapshot(_world({1: "new"}, []), checkpoint=checkpoint)
    checkpoint.assert_called_once_with(0)
    assert store.event_cursor() == 7
    assert [row["title"] for row in fresh.rows["issue"]] == ["new"]
    assert store.run_snapshot(offline=True).rows == fresh.rows
