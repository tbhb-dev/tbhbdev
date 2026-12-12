import argparse
import json
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import read

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest


def _p(nodes: list[object], **kw: object) -> dict[str, object]:
    info = {"hasNextPage": kw.get("has_next", False), "endCursor": kw.get("cursor")}
    return {"nodes": nodes, "totalCount": kw.get("total", len(nodes)), "pageInfo": info}


def _n(number: int, **kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": f"I_{number}",
        "number": number,
        "title": "T",
        "state": "OPEN",
        "body": "",
        "issueType": {"name": "Task"},
        "updatedAt": "2026-12-12T00:00:00Z",
        "lastEditedAt": None,
        "issueFieldValues": kw.get("fields", _p([])),
        "labels": kw.get("labels", _p([])),
    }
    return base | cast("dict[str, object]", kw.get("extra", {}))


def _run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    graphql: Callable[[object, str, dict[str, object]], dict[str, object]],
    include: list[str] | None = None,
) -> tuple[int, dict[str, object]]:
    monkeypatch.setattr(read, "GitHubClient", type("C", (), {"graphql": graphql}))
    keys = ("state", "type", "status", "priority", "label", "run", "pr", "query")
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
        **dict.fromkeys(keys),
    )
    return read.run_if_requested(args) or 0, json.loads(capsys.readouterr().out)


def test_inline_connections_and_pagination(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queries: list[str] = []
    extra = {
        k: _p([])
        for k in ("comments", "subIssues", "blockedBy", "blocking", "relatesTo")
    }
    extra["parent"] = None
    id1 = {"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000001"}
    id2 = {"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000002"}
    n1 = _n(1, fields=_p([id1]), extra=extra)
    n2 = _n(
        2,
        fields=_p([{"field": {"name": "S"}}], has_next=True, cursor="c2", total=2),
        extra=extra,
    )

    def graphql(_s: object, q: str, _v: dict[str, object]) -> dict[str, object]:
        queries.append(q)
        is_repo = "page: issues(" in q
        return {
            "data": {
                "repository" if is_repo else "node": {
                    "page": _p([n1, n2]) if is_repo else _p([id2], total=2)
                }
            }
        }

    code, res = _run(monkeypatch, capsys, graphql, ["notes", "relations"])
    assert code == 0
    assert res["complete"] is True
    assert len(queries) == 2


def test_assigns_missing_org_id_and_reports_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assigned: list[dict[str, object]] = []

    def graphql_ok(_s: object, q: str, v: dict[str, object]) -> dict[str, object]:
        if "page: issues(" in q:
            return {"data": {"repository": {"page": _p([_n(84)])}}}
        if "organization(" in q:
            return {
                "data": {
                    "organization": {
                        "issueFields": {"nodes": [{"id": "F", "name": "ID"}]}
                    }
                }
            }
        assigned.append(v)
        return {"data": {"setIssueFieldValue": {"issue": {"id": "I_84"}}}}

    code, res = _run(monkeypatch, capsys, graphql_ok)
    assert code == 0
    assert res["complete"] is True
    [arg] = cast("list[dict[str, object]]", assigned[0]["fields"])
    assert res["issues"][0]["id"] == arg["textValue"]

    n_bad = _n(
        86,
        fields=_p(
            [{"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000086"}]
        ),
        labels=None,
    )

    def graphql_err(_s: object, q: str, _v: dict[str, object]) -> dict[str, object]:
        if "page: issues(" in q:
            return {"data": {"repository": {"page": _p([_n(84), n_bad])}}}
        return {"data": {"organization": {"issueFields": {"nodes": []}}}}

    code2, res2 = _run(monkeypatch, capsys, graphql_err)
    assert code2 == 2
    assert res2["complete"] is False
    assert res2["problems"] == [
        "octo/demo#84: missing or restricted issue UUID",
        "octo/demo#86 labels: restricted or unavailable",
    ]
