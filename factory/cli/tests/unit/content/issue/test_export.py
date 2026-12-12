import argparse
import json
from contextlib import nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import export

if TYPE_CHECKING:
    import pytest

_ID = "12345678-1234-4234-8234-123456789abc"


def test_issue_export_uses_inline_connections(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    def p(n: list[object]) -> dict[str, object]:
        return {"nodes": n, "totalCount": len(n), "pageInfo": {"hasNextPage": False}}

    tl = [{"__typename": "ClosedEvent", "createdAt": "2026-01-03"}]
    node = {
        "id": "i1",
        "number": 7,
        "title": "T",
        "body": "B",
        "state": "CLOSED",
        "updatedAt": "2026-01-01T00:00:00Z",
        "labels": p([]),
        "parent": None,
        "issueFieldValues": p([{"text": _ID, "field": {"name": "ID"}}]),
        "comments": p([]),
        "subIssues": p([]),
        "blockedBy": p([]),
        "blocking": p([]),
        "relatesTo": p([]),
        "timelineItems": p(tl),
    }

    def gql(_s: object, q: str, _v: dict[str, object]) -> dict[str, object]:
        calls.append(q)
        return {"data": {"repository": {"page": p([node])}}}

    def _mk() -> object:
        r = vars(export)["_GitHubReader"]()
        r.api = type("A", (), {"graphql": gql})()
        return r

    j = SimpleNamespace(
        watermark=lambda: 0, lock_ids=lambda _i: nullcontext(), receipts=list
    )
    monkeypatch.setattr(export, "IssueJournal", lambda: j)
    monkeypatch.setattr(export, "_GitHubReader", _mk)
    status = export.run_if_requested(
        argparse.Namespace(verb="export", repo=["O/S"], recovery=None, decision=None)
    )
    res = json.loads(capsys.readouterr().out)
    assert status == 0
    assert res["complete"] is True
    assert len(calls) == 1
    assert cast("list[dict[str, object]]", res["issues"])[0]["id"] == _ID
