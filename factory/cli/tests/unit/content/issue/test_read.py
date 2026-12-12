import argparse
import json
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import read

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest


def _p(nodes: list[object], **kw: object) -> dict[str, object]:
    info = {"hasNextPage": kw.get("has_next", False), "endCursor": kw.get("c")}
    return {"nodes": nodes, "totalCount": kw.get("total", len(nodes)), "pageInfo": info}


def _n(
    num: int, fields: object = None, labels: object = None, **extra: object
) -> dict[str, object]:
    return {
        "id": f"I_{num}",
        "number": num,
        "title": "T",
        "state": "OPEN",
        "body": "",
        "issueType": {"name": "Task"},
        "updatedAt": "2026-12-12T00:00:00Z",
        "lastEditedAt": None,
        "issueFieldValues": _p([]) if fields is None else fields,
        "labels": _p([]) if labels is None else labels,
        **extra,
    }


def _run(
    mp: pytest.MonkeyPatch,
    cap: pytest.CaptureFixture[str],
    gql: Callable[[object, str, dict[str, object]], dict[str, object]],
    include: list[str] | None = None,
) -> tuple[int, dict[str, object]]:
    mp.setattr(read, "GitHubClient", type("C", (), {"graphql": gql}))
    k = ("state", "type", "status", "priority", "label", "run", "pr", "query")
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
        **dict.fromkeys(k),
    )
    return read.run_if_requested(args) or 0, json.loads(cap.readouterr().out)


def test_inline_and_pagination(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    qs: list[str] = []
    ex = {"parent": None} | {
        k: _p([])
        for k in ("comments", "subIssues", "blockedBy", "blocking", "relatesTo")
    }
    id1 = {"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000001"}
    id2 = {"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000002"}
    n1 = _n(1, _p([id1]), **ex)
    n2 = _n(2, _p([{"field": {"name": "S"}}], has_next=True, c="c2", total=2), **ex)

    def gql(_s: object, q: str, _v: dict[str, object]) -> dict[str, object]:
        qs.append(q)
        r = "page: issues(" in q
        return {
            "data": {
                "repository" if r else "node": {
                    "page": _p([n1, n2]) if r else _p([id2], total=2)
                }
            }
        }

    code, res = _run(monkeypatch, capsys, gql, ["notes", "relations"])
    assert code == 0
    assert res["complete"] is True
    assert len(qs) == 2


def test_missing_org_id_assignment_and_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assigned: list[dict[str, object]] = []

    def gql_ok(_s: object, q: str, v: dict[str, object]) -> dict[str, object]:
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

    code, res = _run(monkeypatch, capsys, gql_ok)
    [arg] = cast("list[dict[str, object]]", assigned[0]["fields"])
    assert code == 0
    assert res["complete"] is True
    assert res["issues"][0]["id"] == arg["textValue"]

    n_bad = _n(
        86,
        _p([{"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000086"}]),
        None,
    )

    def gql_err(_s: object, q: str, _v: dict[str, object]) -> dict[str, object]:
        if "page: issues(" in q:
            return {"data": {"repository": {"page": _p([_n(84), n_bad])}}}
        return {"data": {"organization": {"issueFields": {"nodes": []}}}}

    code2, res2 = _run(monkeypatch, capsys, gql_err)
    assert code2 == 2
    assert res2["complete"] is False
    assert res2["problems"] == [
        "octo/demo#84: missing or restricted issue UUID",
        "octo/demo#86 labels: restricted or unavailable",
    ]
