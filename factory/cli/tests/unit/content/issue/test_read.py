import argparse
import json
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import read

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest


def _page(nodes: list[object], **kw: object) -> dict[str, object]:
    info = {"hasNextPage": kw.get("has_next", False), "endCursor": kw.get("cursor")}
    return {"nodes": nodes, "totalCount": kw.get("total", len(nodes)), "pageInfo": info}


def _node(number: int, **kw: object) -> dict[str, object]:
    return {
        "id": f"Issue_{number}",
        "number": number,
        "title": "Issue",
        "state": "OPEN",
        "body": "",
        "issueType": {"name": "Task"},
        "updatedAt": "2026-12-12T00:00:00Z",
        "lastEditedAt": None,
        "issueFieldValues": kw.get("fields", _page([])),
        "labels": kw.get("labels", _page([])),
        **cast("dict[str, object]", kw.get("extra", {})),
    }


def _run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    graphql: Callable[[object, str, dict[str, object]], dict[str, object]],
    include: list[str] | None = None,
) -> tuple[int, dict[str, object]]:
    monkeypatch.setattr(read, "GitHubClient", type("C", (), {"graphql": graphql}))
    names = ("state", "type", "status", "priority", "label", "run", "pr", "query")
    args = argparse.Namespace(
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
        **dict.fromkeys(names),
    )
    return read.run_if_requested(args) or 0, json.loads(capsys.readouterr().out)


def test_inline_connections_and_pagination(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queries: list[str] = []
    extra = {
        "comments": _page(
            [{"id": "C_1", "body": "N", "updatedAt": "2026-12-12T00:00:00Z"}]
        ),
        "parent": None,
        "subIssues": _page([]),
        "blockedBy": _page([]),
        "blocking": _page([]),
        "relatesTo": _page([]),
    }
    id1 = {"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000001"}
    id2 = {"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000002"}
    n1 = _node(1, fields=_page([id1]), extra=extra)
    n2 = _node(
        2,
        fields=_page(
            [{"field": {"name": "S"}, "selected": "R"}],
            has_next=True,
            cursor="c2",
            total=2,
        ),
        extra=extra,
    )

    def graphql(_s: object, query: str, _v: dict[str, object]) -> dict[str, object]:
        queries.append(query)
        page = _page([n1, n2]) if "page: issues(" in query else _page([id2], total=2)
        return {
            "data": {
                "repository" if "page: issues(" in query else "node": {"page": page}
            }
        }

    code, result = _run(monkeypatch, capsys, graphql, ["notes", "relations"])
    assert code == 0
    assert result["complete"] is True
    assert len(queries) == 2


def test_assigns_missing_org_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assigned: list[dict[str, object]] = []

    def graphql(
        _s: object, query: str, variables: dict[str, object]
    ) -> dict[str, object]:
        if "page: issues(" in query:
            return {"data": {"repository": {"page": _page([_node(84)])}}}
        if "organization(" in query:
            return {
                "data": {
                    "organization": {
                        "issueFields": {"nodes": [{"id": "F", "name": "ID"}]}
                    }
                }
            }
        assigned.append(variables)
        return {"data": {"setIssueFieldValue": {"issue": {"id": "Issue_84"}}}}

    code, result = _run(monkeypatch, capsys, graphql)
    assert code == 0
    assert result["complete"] is True
    [field_arg] = cast("list[dict[str, object]]", assigned[0]["fields"])
    assert result["issues"][0]["id"] == field_arg["textValue"]


def test_incomplete_on_id_and_inline_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    n_bad = _node(
        86,
        fields=_page(
            [{"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000086"}]
        ),
        labels=None,
    )

    def graphql(_s: object, query: str, _v: dict[str, object]) -> dict[str, object]:
        if "page: issues(" in query:
            return {"data": {"repository": {"page": _page([_node(84), n_bad])}}}
        if "organization(" in query:
            return {"data": {"organization": {"issueFields": {"nodes": []}}}}
        return {}

    code, result = _run(monkeypatch, capsys, graphql)
    assert code == 2
    assert result["complete"] is False
    assert result["problems"] == [
        "octo/demo#84: missing or restricted issue UUID",
        "octo/demo#86 labels: restricted or unavailable",
    ]
