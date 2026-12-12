import argparse
import json
from contextlib import nullcontext
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import export

if TYPE_CHECKING:
    import pytest

_ID = "12345678-1234-4234-8234-123456789abc"


class _FakeJournal:
    def watermark(self) -> int:
        return 0

    def lock_ids(self, _ids: list[str]) -> object:
        return nullcontext()

    def receipts(self) -> list[object]:
        return []


def test_issue_export_uses_inline_connections_without_per_issue_queries(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    def _page(nodes: list[object]) -> dict[str, object]:
        return {
            "nodes": nodes,
            "totalCount": len(nodes),
            "pageInfo": {"hasNextPage": False},
        }

    comments = [{"id": "c1", "body": "Note", "updatedAt": "2026-01-02"}]
    blocked_by = [{"number": 3, "repository": {"nameWithOwner": "o/x"}}]
    timeline = [{"__typename": "ClosedEvent", "createdAt": "2026-01-03"}]
    inline_issue = {
        "id": "issue-node",
        "number": 7,
        "title": "Issue title",
        "body": "Issue body",
        "state": "CLOSED",
        "updatedAt": "2026-01-01T00:00:00Z",
        "issueFieldValues": _page([{"text": _ID, "field": {"name": "ID"}}]),
        "labels": _page([]),
        "comments": _page(comments),
        "parent": None,
        "subIssues": _page([]),
        "blockedBy": _page(blocked_by),
        "blocking": _page([]),
        "relatesTo": _page([]),
        "timelineItems": _page(timeline),
    }

    class _FakeApi:
        def graphql(
            self, query: str, _variables: dict[str, object]
        ) -> dict[str, object]:
            calls.append(query)
            assert "page: issues(" in query
            return {"data": {"repository": {"page": _page([inline_issue])}}}

    real_reader_cls = getattr(export, "_GitHubReader")  # noqa: B009

    def _make_reader() -> object:
        reader = real_reader_cls()
        reader.api = cast("object", _FakeApi())  # type: ignore[assignment]
        return reader

    monkeypatch.setattr(export, "IssueJournal", _FakeJournal)
    monkeypatch.setattr(export, "_GitHubReader", _make_reader)
    args = argparse.Namespace(
        verb="export", repo=["O/Source"], recovery=None, decision=None
    )
    status = export.run_if_requested(args)
    result = json.loads(capsys.readouterr().out)
    assert status == 0
    assert result["complete"] is True
    assert len(calls) == 1
    [issue] = cast("list[dict[str, object]]", result["issues"])
    assert issue["id"] == _ID
    assert issue["edges"] == {
        "subIssues": [],
        "blockedBy": ["o/x#3"],
        "blocking": [],
        "relatesTo": [],
        "parent": None,
    }
    assert issue["transitions"] == timeline
