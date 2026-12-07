"""Unit tests for the SQLite issue snapshot store."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.content.issue_snapshot import (
    DeliveryEvent,
    IssueSnapshotStore,
    SnapshotScope,
)
from tbhbdev.content_model import Json, Refused

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class _FakeClient:
    def __init__(self, handler: Callable[[str, Json], Json]) -> None:
        self._handler = handler

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        msg = f"unexpected REST call: {method} {path} ({payload is not None})"
        raise AssertionError(msg)

    def graphql(self, query: str, variables: Json) -> Json:
        return self._handler(query, variables)


def _page(nodes: list[Json], cursor: str | None = None) -> Json:
    return {
        "nodes": nodes,
        "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
    }


def _issue(num: int, title: str, *, more_comments: bool = False) -> Json:
    comments: list[Json] = [{"id": "IC_1", "body": "First"}] if more_comments else []
    return {
        "id": f"ISSUE_{num}",
        "number": num,
        "title": title,
        "state": "OPEN",
        "issueFieldValues": _page([]),
        "labels": _page([]),
        "comments": _page(comments, "C1" if more_comments else None),
    }


def _repo(issues: list[Json], cursor: str | None = None) -> Json:
    return {
        "data": {
            "repository": {
                "nameWithOwner": "tbhb-dev/alpha",
                "visibility": "PUBLIC",
                "issues": _page(issues, cursor),
            }
        }
    }


def test_v1_edit_during_bootstrap_is_replayed_and_published(tmp_path: Path) -> None:
    """V1: Edit one issue during bootstrap and find the edit in published rows."""
    store = IssueSnapshotStore(
        tmp_path / "v1.sqlite3", SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
    )

    def handler(query: str, variables: Json) -> Json:
        if "repository(" in query:
            if variables.get("cursor") is None:
                return _repo([_issue(1, "Before edit")], cursor="PAGE2")
            ev = DeliveryEvent(
                "issue",
                "upsert",
                "tbhb-dev/alpha#1",
                {"title": "Edited", "state": "closed"},
            )
            store.deliver(ev)
            return _repo([_issue(2, "Second page")])
        if "ProjectV2" in query:
            fvals = _page([{"name": "In progress", "field": {"name": "Status"}}])
            item: Json = {
                "id": "PVTI_1",
                "content": {
                    "number": 1,
                    "repository": {"nameWithOwner": "tbhb-dev/alpha"},
                },
                "fieldValues": fvals,
            }
            return {"data": {"node": {"id": "PVT_WORK", "items": _page([item])}}}
        raise AssertionError(query)

    store.bootstrap(_FakeClient(handler), work_project="PVT_WORK")

    issues = store.list_rows("issue")
    assert [r["address"] for r in issues] == ["tbhb-dev/alpha#1", "tbhb-dev/alpha#2"]
    assert (issues[0]["title"], issues[0]["state"]) == ("Edited", "closed")
    assert len(store.list_rows("repository")) == 1
    work = store.list_rows("work_item")
    assert (len(work), work[0]["issue_address"], work[0]["status"]) == (
        1,
        "tbhb-dev/alpha#1",
        "In progress",
    )


def test_v2_failed_nested_page_publishes_nothing(tmp_path: Path) -> None:
    """V2: A test fails one nested page and publishes nothing."""
    store = IssueSnapshotStore(
        tmp_path / "v2.sqlite3", SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
    )

    def handler(query: str, _variables: Json) -> Json:
        if "repository(" in query:
            return _repo([_issue(1, "Nested", more_comments=True)])
        if "node(id: $id)" in query and "comments(" in query:
            msg = "GitHub GraphQL nested page failed"
            raise RuntimeError(msg)
        raise AssertionError(query)

    with pytest.raises(Refused, match="nested page"):
        store.bootstrap(_FakeClient(handler))

    assert all(store.list_rows(k) == [] for k in ("issue", "repository", "work_item"))
