import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, cast

import pytest
from unit.content import snapshot_cases as sc

from tbhbdev.content import issue_export
from tbhbdev.content import issue_snapshot as snap
from tbhbdev.content.issue_journal import IssueJournal
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable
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
    }


_ADDRESS = "tbhb-dev/alpha#2"
_MOVED = "tbhb-dev/alpha#3"
_ITEM: Json = {
    "id": "PVTI_1",
    "content": {"number": 1, "repository": {"nameWithOwner": "tbhb-dev/alpha"}},
    "fieldValues": sc.sp([]),
}


class _Api:
    def __init__(
        self, pages: Callable[[], Json], rest: Callable[[], Json] | None = None
    ) -> None:
        self.pages, self.moved = pages, rest
        self.requests: list[Json] = []

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert (method, path, payload) == (
            "GET",
            "/repos/tbhb-dev/alpha/issues/3",
            None,
        )
        if self.moved is None:
            raise RuntimeError(path)
        return self.moved()

    def graphql(self, query: str, variables: Json) -> Json:
        self.requests.append(variables)
        if "repository(" in query:
            return self.pages()
        return {"data": {"node": {"id": "PVT_WORK", "items": sc.sp([_ITEM])}}}


def _issues() -> Json:
    return sc.snap_repo([sc.snap_issue(1, "Old"), sc.snap_issue(2, "New")])


def _at(value: object, *path: str | int) -> object:
    for key in path:
        if isinstance(key, str):
            value = cast("Json", value)[key]
        else:
            value = cast("list[object]", value)[key]
    return value


def _journal(tmp_path: Path, issue_id: str = _ADDRESS) -> IssueJournal:
    journal = IssueJournal(root=tmp_path / "journal")
    with journal.request("req-1", origin="private-origin-1"):
        receipt = journal.reserve("digest", ["create"], issue_id)
    journal.advance(receipt, "create", issue_id)
    return journal


def _export(
    tmp_path: Path,
    api: _Api,
    journal: IssueJournal,
    since: Json | None = None,
    project: str | None = None,
) -> Json:
    scope = snap.SnapshotScope("cred", ("tbhb-dev/alpha",))
    store = snap.IssueSnapshotStore(tmp_path / "read-cache.sqlite3", scope)
    return issue_export.export_changes(
        api, store, journal, since=since or {}, work_project=project
    )


def test_v1_new_issue_exports_with_the_receipt_origin_without_a_cache(
    tmp_path: Path,
) -> None:
    journal = _journal(tmp_path)
    result = _export(tmp_path, _Api(_issues), journal)
    assert result["complete"] is True
    assert result["w0"] == result["w1"] == {_ADDRESS: 1}
    issue = _at(result, "issues", 0)
    assert len(cast("list[object]", result["issues"])) == 1
    assert _at(issue, "id") == _at(issue, "address") == _ADDRESS
    assert _at(issue, "node_id") == "ISSUE_2"
    assert _at(issue, "origin") == "private-origin-1"
    assert _at(issue, "revisions") == {"req-1": {"base": 0, "current": 1}}
    assert _at(issue, "transitions") == ["create"]
    again = _export(tmp_path, _Api(_issues), journal, {"w1": result["w1"]})
    assert again["issues"] == []


def test_v2_removed_work_member_and_hidden_page(tmp_path: Path) -> None:
    since: Json = {"work_members": ["tbhb-dev/alpha#1", "tbhb-dev/alpha#9"]}
    result = _export(tmp_path, _Api(_issues), _journal(tmp_path), since, "PVT_WORK")
    assert result["complete"] is True
    assert result["removed_work_members"] == ["tbhb-dev/alpha#9"]

    hidden = _export(
        tmp_path, _Api(lambda: sc.snap_repo([], cursor="C1")), _journal(tmp_path)
    )
    assert hidden["complete"] is False
    assert "repeated cursor" in str(_at(hidden, "problems", 0))
    assert _at(hidden, "issues", 0, "origin") == "private-origin-1"
    assert "title" not in cast("Json", _at(hidden, "issues", 0))


@pytest.mark.parametrize(
    ("moved", "problem"),
    [
        (None, "missing from the inventory without a transfer"),
        (lambda: {"repository_url": "https://x/repos/o/gone", "number": 5}, "o/gone#5"),
        (
            lambda: {"repository_url": "https://x/repos/tbhb-dev/alpha", "number": 3},
            "without",
        ),
    ],
)
def test_unexplained_removal_and_inaccessible_transfer_are_incomplete(
    tmp_path: Path, moved: Callable[[], Json] | None, problem: str
) -> None:
    result = _export(tmp_path, _Api(_issues, moved), _journal(tmp_path, _MOVED))
    assert result["complete"] is False
    assert problem in str(_at(result, "problems", 0))


def test_followed_transfer_exports_the_moved_row(tmp_path: Path) -> None:
    def moved() -> Json:
        return {"repository_url": "https://x/repos/tbhb-dev/alpha", "number": 1}

    result = _export(tmp_path, _Api(_issues, moved), _journal(tmp_path, _MOVED))
    assert result["complete"] is True
    assert _at(result, "issues", 0, "address") == "tbhb-dev/alpha#1"
