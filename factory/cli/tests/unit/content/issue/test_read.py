import argparse
import json
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import read

if TYPE_CHECKING:
    import pytest


def _inline_page(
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


def _issue_node(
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
        "issueFieldValues": _inline_page([]) if fields is None else fields,
        "labels": _inline_page([]) if labels is None else labels,
        **(extra or {}),
    }


def _list_args(*, include: list[str] | None = None) -> argparse.Namespace:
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
        state=None,
        type=None,
        status=None,
        priority=None,
        label=None,
        run=None,
        pr=None,
        query=None,
    )


def test_issue_list_fresh_uses_inline_connections_without_per_issue_queries(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queries: list[str] = []
    node = _issue_node(
        1,
        fields=_inline_page(
            [{"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000001"}]
        ),
        labels=_inline_page([{"name": "backend"}]),
        extra={
            "comments": _inline_page(
                [{"id": "C_1", "body": "Note", "updatedAt": "2026-12-12T00:00:00Z"}]
            ),
            "parent": None,
            "subIssues": _inline_page([]),
            "blockedBy": _inline_page([]),
            "blocking": _inline_page([]),
            "relatesTo": _inline_page([]),
        },
    )

    class _FakeClient:
        def graphql(self, query: str, _variables: object) -> dict[str, object]:
            queries.append(query)
            return {"data": {"repository": {"page": _inline_page([node])}}}

    monkeypatch.setattr(read, "GitHubClient", _FakeClient)
    assert read.run_if_requested(_list_args(include=["notes", "relations"])) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert result["problems"] == []
    assert [issue["labels"] for issue in result["issues"]] == [["backend"]]
    assert len(queries) == 1


def test_issue_list_fresh_assigns_missing_org_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assigned: list[dict[str, object]] = []
    configured: list[tuple[str, bool]] = []
    node = _issue_node(84)

    class _FakeClient:
        def configure(self, repo: str, *, projects: bool = False) -> None:
            configured.append((repo, projects))

        def graphql(
            self, query: str, variables: dict[str, object]
        ) -> dict[str, object]:
            if "page: issues(" in query:
                return {"data": {"repository": {"page": _inline_page([node])}}}
            if "organization(login:" in query:
                return {
                    "data": {
                        "organization": {
                            "issueFields": {"nodes": [{"id": "Field_ID", "name": "ID"}]}
                        }
                    }
                }
            assert "setIssueFieldValue(" in query
            assigned.append(variables)
            return {"data": {"setIssueFieldValue": {"issue": {"id": "Issue_84"}}}}

    monkeypatch.setattr(read, "GitHubClient", _FakeClient)
    assert read.run_if_requested(_list_args()) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert result["problems"] == []
    assert configured == [("octo/demo", True)]
    assert len(assigned) == 1
    [fields_arg] = cast("list[dict[str, object]]", assigned[0]["fields"])
    assert fields_arg["fieldId"] == "Field_ID"
    assert result["issues"][0]["id"] == fields_arg["textValue"]


def test_issue_list_fresh_reports_missing_id_when_assignment_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    node = _issue_node(84)

    class _FakeClient:
        def graphql(self, query: str, _variables: object) -> dict[str, object]:
            if "page: issues(" in query:
                return {"data": {"repository": {"page": _inline_page([node])}}}
            if "organization(login:" in query:
                return {
                    "data": {
                        "organization": {
                            "issueFields": {"nodes": [{"id": "Field_ID", "name": "ID"}]}
                        }
                    }
                }
            msg = "no write token"
            raise RuntimeError(msg)

    monkeypatch.setattr(read, "GitHubClient", _FakeClient)
    assert read.run_if_requested(_list_args()) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is False
    assert result["problems"] == ["octo/demo#84: missing or restricted issue UUID"]


def test_issue_list_fresh_reports_missing_id_when_org_has_no_id_field(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    node = _issue_node(85)

    class _FakeClient:
        def graphql(self, query: str, _variables: object) -> dict[str, object]:
            if "page: issues(" in query:
                return {"data": {"repository": {"page": _inline_page([node])}}}
            return {"data": {"organization": {"issueFields": {"nodes": []}}}}

    monkeypatch.setattr(read, "GitHubClient", _FakeClient)
    assert read.run_if_requested(_list_args()) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is False
    assert result["problems"] == ["octo/demo#85: missing or restricted issue UUID"]


def test_issue_list_fresh_reports_restricted_inline_connection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    node = _issue_node(
        86,
        fields=_inline_page(
            [{"field": {"name": "ID"}, "text": "00000000-0000-4000-8000-000000000086"}]
        ),
        labels=None,
        extra={"labels": None},
    )

    class _FakeClient:
        def graphql(self, _query: str, _variables: object) -> dict[str, object]:
            return {"data": {"repository": {"page": _inline_page([node])}}}

    monkeypatch.setattr(read, "GitHubClient", _FakeClient)
    assert read.run_if_requested(_list_args()) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is False
    assert result["problems"] == ["octo/demo#86 labels: restricted or unavailable"]


def test_issue_list_fresh_paginates_truncated_inline_connection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queries: list[str] = []
    node = _issue_node(
        2,
        fields=_inline_page(
            [{"field": {"name": "Work status"}, "selected": "Ready"}],
            has_next=True,
            cursor="f-next",
            total=2,
        ),
    )

    class _FakeClient:
        def graphql(
            self, query: str, variables: dict[str, object]
        ) -> dict[str, object]:
            queries.append(query)
            if "page: issues(" in query:
                return {"data": {"repository": {"page": _inline_page([node])}}}
            assert "page: issueFieldValues(" in query
            assert variables == {"id": "Issue_2", "cursor": "f-next"}
            return {
                "data": {
                    "node": {
                        "page": _inline_page(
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

    monkeypatch.setattr(read, "GitHubClient", _FakeClient)
    assert read.run_if_requested(_list_args()) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert result["issues"][0]["id"] == "00000000-0000-4000-8000-000000000002"
    assert len(queries) == 2
