import argparse
import json
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.content.issue import read

if TYPE_CHECKING:
    from collections.abc import Callable


def _page(
    nodes: list[object],
    *,
    has_next: bool = False,
    cursor: str | None = None,
    total: int | None = None,
) -> dict[str, object]:
    return {
        "nodes": nodes,
        "totalCount": len(nodes) if total is None else total,
        "pageInfo": {"hasNextPage": has_next, "endCursor": cursor},
    }


def _node(
    number: int = 84,
    *,
    fields: object = None,
    labels: object = None,
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "id": f"Issue_{number}",
        "number": number,
        "title": "GitHub-only issue",
        "state": "OPEN",
        "body": "",
        "issueType": {"name": "Task"},
        "updatedAt": "2026-12-12T00:00:00Z",
        "lastEditedAt": None,
        "issueFieldValues": _page([]) if fields is None else fields,
        "labels": _page([]) if labels is None else labels,
        **(extra or {}),
    }


def _args(*, include: list[str] | None = None) -> argparse.Namespace:
    filters = dict.fromkeys(
        ("state", "type", "status", "priority", "label", "run", "pr", "query")
    )
    return argparse.Namespace(
        verb="list",
        repo=["octo/demo"],
        fresh=True,
        offline=False,
        snapshot=False,
        cursor=0,
        limit=None,
        include=include,
        json=True,
        plan=None,
        **filters,
    )


def test_inline_connections_avoid_per_issue_queries(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queries: list[str] = []
    node = _node(
        1,
        fields=_page(
            [{"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000001"}]
        ),
        labels=_page([{"name": "backend"}]),
        extra={
            "comments": _page(
                [{"id": "C_1", "body": "Note", "updatedAt": "2026-12-12T00:00:00Z"}]
            ),
            "parent": None,
            "subIssues": _page([]),
            "blockedBy": _page([]),
            "blocking": _page([]),
            "relatesTo": _page([]),
        },
    )

    class _Fake:
        def graphql(self, query: str, _v: object) -> dict[str, object]:
            queries.append(query)
            return {"data": {"repository": {"page": _page([node])}}}

    monkeypatch.setattr(read, "GitHubClient", _Fake)
    assert read.run_if_requested(_args(include=["notes", "relations"])) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert result["problems"] == []
    assert [i["labels"] for i in result["issues"]] == [["backend"]]
    assert len(queries) == 1


def test_assigns_missing_org_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assigned: list[dict[str, object]] = []
    configured: list[tuple[str, bool]] = []

    class _Fake:
        def configure(self, repo: str, *, projects: bool = False) -> None:
            configured.append((repo, projects))

        def graphql(
            self, query: str, variables: dict[str, object]
        ) -> dict[str, object]:
            if "page: issues(" in query:
                return {"data": {"repository": {"page": _page([_node(84)])}}}
            if "organization(login:" in query:
                return {
                    "data": {
                        "organization": {
                            "issueFields": {"nodes": [{"id": "Field_ID", "name": "ID"}]}
                        }
                    }
                }
            assigned.append(variables)
            return {"data": {"setIssueFieldValue": {"issue": {"id": "Issue_84"}}}}

    monkeypatch.setattr(read, "GitHubClient", _Fake)
    assert read.run_if_requested(_args()) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert configured == [("octo/demo", True)]
    [field_arg] = cast("list[dict[str, object]]", assigned[0]["fields"])
    assert field_arg["fieldId"] == "Field_ID"
    assert result["issues"][0]["id"] == field_arg["textValue"]


@pytest.mark.parametrize(
    ("node", "reply", "problem"),
    [
        (
            _node(84),
            lambda q: (
                {
                    "data": {
                        "organization": {
                            "issueFields": {"nodes": [{"id": "F", "name": "ID"}]}
                        }
                    }
                }
                if "organization" in q
                else (_ for _ in ()).throw(RuntimeError("x"))
            ),
            "octo/demo#84: missing or restricted issue UUID",
        ),
        (
            _node(85),
            lambda _q: {"data": {"organization": {"issueFields": {"nodes": []}}}},
            "octo/demo#85: missing or restricted issue UUID",
        ),
        (
            _node(
                86,
                fields=_page(
                    [
                        {
                            "field": {"name": "ID"},
                            "text": "00000000-0000-4000-8000-000000000086",
                        }
                    ]
                ),
                extra={"labels": None},
            ),
            lambda _q: {},
            "octo/demo#86 labels: restricted or unavailable",
        ),
    ],
)
def test_incomplete_on_id_or_inline_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    node: dict[str, object],
    reply: Callable[[str], dict[str, object]],
    problem: str,
) -> None:
    class _Fake:
        def graphql(self, query: str, _v: object) -> dict[str, object]:
            return (
                {"data": {"repository": {"page": _page([node])}}}
                if "page: issues(" in query
                else reply(query)
            )

    monkeypatch.setattr(read, "GitHubClient", _Fake)
    assert read.run_if_requested(_args()) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is False
    assert result["problems"] == [problem]


def test_paginates_truncated_inline_connection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queries: list[str] = []
    node = _node(
        2,
        fields=_page(
            [{"field": {"name": "Work status"}, "selected": "Ready"}],
            has_next=True,
            cursor="f-next",
            total=2,
        ),
    )

    class _Fake:
        def graphql(
            self, query: str, variables: dict[str, object]
        ) -> dict[str, object]:
            queries.append(query)
            if "page: issues(" in query:
                return {"data": {"repository": {"page": _page([node])}}}
            assert variables == {"id": "Issue_2", "cursor": "f-next"}
            return {
                "data": {
                    "node": {
                        "page": _page(
                            [
                                {
                                    "field": {"name": "ID"},
                                    "text": "00000000-0000-4000-8000-000000000002",
                                }
                            ],
                            total=2,
                        )
                    }
                }
            }

    monkeypatch.setattr(read, "GitHubClient", _Fake)
    assert read.run_if_requested(_args()) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert len(queries) == 2
