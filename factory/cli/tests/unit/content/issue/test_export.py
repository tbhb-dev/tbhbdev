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

    def _p(nodes: list[object]) -> dict[str, object]:
        return {
            "nodes": nodes,
            "totalCount": len(nodes),
            "pageInfo": {"hasNextPage": False},
        }

    timeline = [{"__typename": "ClosedEvent", "createdAt": "2026-01-03"}]
    node = {
        "id": "i1",
        "number": 7,
        "title": "T",
        "body": "B",
        "state": "CLOSED",
        "updatedAt": "2026-01-01T00:00:00Z",
        "labels": _p([]),
        "parent": None,
        "issueFieldValues": _p([{"text": _ID, "field": {"name": "ID"}}]),
        "comments": _p([]),
        "subIssues": _p([]),
        "blockedBy": _p([]),
        "blocking": _p([]),
        "relatesTo": _p([]),
        "timelineItems": _p(timeline),
    }

    def graphql(_s: object, query: str, _v: dict[str, object]) -> dict[str, object]:
        calls.append(query)
        return {"data": {"repository": {"page": _p([node])}}}

    def _make_reader() -> object:
        reader = vars(export)["_GitHubReader"]()
        reader.api = type("A", (), {"graphql": graphql})()
        return reader

    journal = SimpleNamespace(
        watermark=lambda: 0, lock_ids=lambda _i: nullcontext(), receipts=list
    )
    monkeypatch.setattr(export, "IssueJournal", lambda: journal)
    monkeypatch.setattr(export, "_GitHubReader", _make_reader)
    args = argparse.Namespace(verb="export", repo=["O/S"], recovery=None, decision=None)
    assert export.run_if_requested(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert len(calls) == 1
    assert cast("list[dict[str, object]]", result["issues"])[0]["id"] == _ID
