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
    """Scripted GraphQL client for testing snapshot paging and failures."""

    def __init__(self, handler: Callable[[str, Json], Json]) -> None:
        self._handler = handler
        self.calls: list[tuple[str, Json]] = []

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        msg = f"unexpected REST call: {method} {path} ({payload is not None})"
        raise AssertionError(msg)

    def graphql(self, query: str, variables: Json) -> Json:
        self.calls.append((query, variables))
        return self._handler(query, variables)


def _issue_node(
    number: int,
    *,
    title: str,
    has_more_comments: bool = False,
    comments: list[Json] | None = None,
) -> Json:
    return {
        "id": f"ISSUE_{number}",
        "number": number,
        "title": title,
        "body": "Issue body.",
        "state": "OPEN",
        "updatedAt": "2026-12-07T00:00:00Z",
        "issueFieldValues": {
            "nodes": [
                {"selected": "Ready", "field": {"name": "Readiness"}},
            ],
            "pageInfo": {"hasNextPage": False, "endCursor": None},
        },
        "labels": {
            "nodes": [{"name": "bug"}],
            "pageInfo": {"hasNextPage": False, "endCursor": None},
        },
        "comments": {
            "nodes": comments if comments is not None else [],
            "pageInfo": {
                "hasNextPage": has_more_comments,
                "endCursor": "C1" if has_more_comments else None,
            },
        },
    }


def _repo_response(
    repo: str,
    issues: list[Json],
    *,
    has_next_page: bool = False,
    end_cursor: str | None = None,
) -> Json:
    return {
        "data": {
            "repository": {
                "nameWithOwner": repo,
                "visibility": "PUBLIC",
                "isArchived": False,
                "defaultBranchRef": {"name": "main"},
                "updatedAt": "2026-12-07T00:00:00Z",
                "issues": {
                    "nodes": issues,
                    "pageInfo": {
                        "hasNextPage": has_next_page,
                        "endCursor": end_cursor,
                    },
                },
            }
        }
    }


def _work_response(
    project_id: str,
    items: list[Json],
    *,
    has_next_page: bool = False,
    end_cursor: str | None = None,
) -> Json:
    return {
        "data": {
            "node": {
                "id": project_id,
                "title": "Work",
                "items": {
                    "nodes": items,
                    "pageInfo": {
                        "hasNextPage": has_next_page,
                        "endCursor": end_cursor,
                    },
                },
            }
        }
    }


def test_scope_isolates_credentials_and_access_sets(tmp_path: Path) -> None:
    db_path = tmp_path / "snapshot.sqlite3"
    scope_a = SnapshotScope("cred-a", ("tbhb-dev/repo-1",))
    scope_b = SnapshotScope("cred-b", ("tbhb-dev/repo-1",))
    scope_c = SnapshotScope("cred-a", ("tbhb-dev/repo-1", "tbhb-dev/repo-2"))

    store_a = IssueSnapshotStore(db_path, scope_a)
    api = _FakeClient(
        lambda _query, variables: _repo_response(
            f"{variables['owner']}/{variables['name']}",
            [_issue_node(1, title="Initial")],
        )
    )
    store_a.bootstrap(api)

    with pytest.raises(Refused, match="scope"):
        IssueSnapshotStore(db_path, scope_b)
    with pytest.raises(Refused, match="scope"):
        IssueSnapshotStore(db_path, scope_c)


def test_v1_edit_during_bootstrap_is_replayed_and_published(tmp_path: Path) -> None:
    """V1: Edit one issue during bootstrap and find the edit in published rows."""
    db_path = tmp_path / "v1.sqlite3"
    scope = SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
    store = IssueSnapshotStore(db_path, scope)

    def handler(query: str, variables: Json) -> Json:
        if "repository(" in query:
            if variables.get("cursor") is None:
                return _repo_response(
                    "tbhb-dev/alpha",
                    [_issue_node(1, title="Before edit")],
                    has_next_page=True,
                    end_cursor="PAGE2",
                )
            # Simulate an edit delivery arriving while bootstrap is still paging.
            store.deliver(
                DeliveryEvent(
                    kind="issue",
                    action="upsert",
                    key="tbhb-dev/alpha#1",
                    payload={"title": "Edited during bootstrap", "state": "closed"},
                )
            )
            return _repo_response(
                "tbhb-dev/alpha",
                [_issue_node(2, title="Second page issue")],
            )
        if "ProjectV2" in query:
            return _work_response(
                "PVT_WORK",
                [
                    {
                        "id": "PVTI_1",
                        "updatedAt": "2026-12-07T00:01:00Z",
                        "content": {
                            "number": 1,
                            "repository": {"nameWithOwner": "tbhb-dev/alpha"},
                        },
                        "fieldValues": {
                            "nodes": [
                                {"name": "In progress", "field": {"name": "Status"}}
                            ],
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                        },
                    }
                ],
            )
        msg = f"unexpected query: {query}"
        raise AssertionError(msg)

    api = _FakeClient(handler)
    store.bootstrap(api, work_project="PVT_WORK")

    edited = store.get_issue("tbhb-dev/alpha#1")
    assert edited is not None
    assert edited["title"] == "Edited during bootstrap"
    assert edited["state"] == "closed"

    all_issues = store.list_issues()
    assert [row["address"] for row in all_issues] == [
        "tbhb-dev/alpha#1",
        "tbhb-dev/alpha#2",
    ]
    assert len(store.list_repository_states()) == 1
    work_items = store.list_work_items()
    assert len(work_items) == 1
    assert work_items[0]["issue_address"] == "tbhb-dev/alpha#1"
    assert work_items[0]["status"] == "In progress"


def test_v2_failed_nested_page_publishes_nothing(tmp_path: Path) -> None:
    """V2: A test fails one nested page and publishes nothing."""
    db_path = tmp_path / "v2.sqlite3"
    scope = SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
    store = IssueSnapshotStore(db_path, scope)

    def handler(query: str, _variables: Json) -> Json:
        if "repository(" in query:
            return _repo_response(
                "tbhb-dev/alpha",
                [
                    _issue_node(
                        1,
                        title="Has nested comments",
                        has_more_comments=True,
                        comments=[
                            {
                                "id": "IC_1",
                                "body": "First",
                                "updatedAt": "2026-12-07T00:00:00Z",
                            }
                        ],
                    )
                ],
            )
        if "node(id: $id)" in query and "comments(" in query:
            msg = "GitHub GraphQL nested page failed"
            raise RuntimeError(msg)
        msg = f"unexpected query: {query}"
        raise AssertionError(msg)

    api = _FakeClient(handler)
    with pytest.raises(Refused, match="nested page"):
        store.bootstrap(api)

    assert store.list_issues() == []
    assert store.list_repository_states() == []
    assert store.list_work_items() == []
    assert store.metadata() is None
