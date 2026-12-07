import json
from datetime import date
from typing import TYPE_CHECKING

from tbhbdev import cli
from tbhbdev.adr_decision import DecisionContext
from tbhbdev.content import issue_snapshot as snap
from tbhbdev.content.decision_read import search_decisions

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _seed_decision_snapshot(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _rec(vals: dict[str, object]) -> str:
        raw = json.dumps({"version": 1, "values": vals})
        return f"Ruling.\n\n```json tbhbdev-record\n{raw}\n```"

    def _conn(nodes: list[dict[str, object]]) -> dict[str, object]:
        return {"nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}

    class _Client:
        def rest(
            self,
            method: str,
            path: str,
            payload: dict[str, object] | None = None,
        ) -> dict[str, object]:
            del method, path, payload
            return {}

        def graphql(
            self, query: str, variables: dict[str, object]
        ) -> dict[str, object]:
            del variables
            if "repository(" not in query:
                return {"data": {}}
            n1 = {
                "id": "n1",
                "number": 1,
                "title": "Use baseline check",
                "body": _rec(
                    {
                        "id": "decision:1",
                        "type": "Decision",
                        "status": "superseded",
                        "decider": "operator",
                        "decided_by": "tbhb",
                        "dates": {"decided": "2026-11-20"},
                        "basis": ["operator-chat-2026-11-20"],
                        "scope": ["factory/cli"],
                        "links": {"superseded_by": ["decision:2"]},
                        "undo": "Revert",
                    }
                ),
                "state": "CLOSED",
                "updatedAt": "2026-11-20T00:00:00Z",
                "parent": None,
                "issueFieldValues": _conn(
                    [
                        {
                            "text": "00000000-0000-4000-8000-000000000001",
                            "field": {"name": "ID"},
                        }
                    ]
                ),
                "labels": _conn([]),
                "comments": _conn(
                    [
                        {
                            "id": "c1",
                            "body": "Note 1",
                            "updatedAt": "2026-11-20T00:00:00Z",
                        }
                    ]
                ),
                "subIssues": _conn([]),
                "blockedBy": _conn([]),
            }
            n2 = {
                "id": "n2",
                "number": 2,
                "title": "Use preflight check",
                "body": _rec(
                    {
                        "id": "decision:2",
                        "type": "Decision",
                        "status": "decided",
                        "decider": "operator",
                        "decided_by": "tbhb",
                        "dates": {"decided": "2026-12-05"},
                        "basis": ["operator-chat-2026-12-05"],
                        "scope": ["factory/cli"],
                        "links": {"supersedes": ["decision:1"]},
                        "undo": "Revert",
                    }
                ),
                "state": "CLOSED",
                "updatedAt": "2026-12-05T00:00:00Z",
                "parent": None,
                "issueFieldValues": _conn(
                    [
                        {
                            "text": "00000000-0000-4000-8000-000000000002",
                            "field": {"name": "ID"},
                        }
                    ]
                ),
                "labels": _conn([]),
                "comments": _conn([]),
                "subIssues": _conn([]),
                "blockedBy": _conn([]),
            }
            return {
                "data": {
                    "repository": {
                        "nameWithOwner": "tbhb-dev/tbhbdev",
                        "visibility": "PUBLIC",
                        "isArchived": False,
                        "defaultBranchRef": {"name": "main"},
                        "updatedAt": "2026-12-10T00:00:00Z",
                        "issues": _conn([n1, n2]),
                    }
                }
            }

    store = snap.IssueSnapshotStore(
        db_path, snap.SnapshotScope("default", ("tbhb-dev/tbhbdev",))
    )
    store.bootstrap(_Client())
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(db_path))


def test_decision_read_commands_show_view_search_list(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "snapshot.sqlite3"
    _seed_decision_snapshot(db_path, monkeypatch)

    assert (
        cli.main(
            [
                "issue",
                "search",
                "preflight",
                "--repo",
                "tbhb-dev/tbhbdev",
                "--scope",
                "factory/cli",
                "--date",
                "2026-12-10",
                "--snapshot",
                "--json",
                "--history",
            ]
        )
        == 0
    )
    search_out = json.loads(capsys.readouterr().out)
    assert search_out["count"] == 1
    assert search_out["matches"][0]["id"] == "decision:2"
    assert search_out["matches"][0]["authority"] == "operator"
    assert "history" in search_out["matches"][0]
    assert isinstance(search_out["index_age"], float)

    assert (
        cli.main(
            [
                "issue",
                "show",
                "decision:1",
                "--repo",
                "tbhb-dev/tbhbdev",
                "--date",
                "2026-12-01",
                "--snapshot",
                "--json",
            ]
        )
        == 0
    )
    show_out = json.loads(capsys.readouterr().out)
    assert show_out["validity"] == "valid"
    assert show_out["issue_state"] == "closed"
    assert show_out["authority"] == "operator"

    assert (
        cli.main(
            [
                "issue",
                "view",
                "tbhb-dev/tbhbdev#1",
                "--date",
                "2026-12-10",
                "--snapshot",
                "--json",
            ]
        )
        == 0
    )
    view_out = json.loads(capsys.readouterr().out)
    assert view_out["issue"]["decision"]["validity"] == "superseded"

    assert (
        cli.main(
            [
                "issue",
                "list",
                "--repo",
                "tbhb-dev/tbhbdev",
                "--date",
                "2026-12-10",
                "--snapshot",
                "--json",
            ]
        )
        == 0
    )
    list_out = json.loads(capsys.readouterr().out)
    assert len(list_out["issues"]) == 2
    assert "decision" in list_out["issues"][0]


def _row(
    number: int, title: str, decided: str, **overrides: object
) -> dict[str, object]:
    record: dict[str, object] = {
        "id": f"decision:{number}",
        "type": "Decision",
        "status": overrides.get("status", "decided"),
        "decider": overrides.get("decider", "operator"),
        "decided_by": overrides.get("decider", "operator"),
        "dates": {"decided": decided, "created": decided},
        "basis": overrides.get("basis", ["operator-chat-2026-11-01"]),
        "scope": overrides.get("scope", []),
        "links": overrides.get("links", {}),
        "undo": "Revert the change.",
    }
    encoded = json.dumps({"version": 1, "values": record})
    body = overrides.get("body", "Decision body.")
    return {
        "id": f"00000000-0000-4000-8000-{number:012d}",
        "address": f"tbhb-dev/tbhbdev#{number}",
        "repo": "tbhb-dev/tbhbdev",
        "number": number,
        "title": title,
        "state": overrides.get("state", "closed"),
        "type": "Decision",
        "body": f"{body}\n\n```json tbhbdev-record\n{encoded}\n```\n",
        "fields": record,
        "comments": overrides.get("comments", []),
        "revisions": {"updated_at": f"{decided}T00:00:00Z"},
    }


def test_v1_superseded_amendment_empty_scope_and_inaccessible_successor() -> None:
    r1 = _row(
        1,
        "Use baseline check for CLI",
        "2026-11-20",
        status="superseded",
        scope=["factory/cli"],
        basis=["operator-chat-2026-11-20"],
        links={"superseded_by": ["decision:2"]},
        body="Initial CLI check ruling.",
    )
    r2 = _row(
        2,
        "Use preflight check for CLI",
        "2026-12-05",
        scope=["factory/cli"],
        basis=["operator-chat-2026-12-05"],
        links={"supersedes": ["decision:1"], "amended_by": ["decision:3"]},
        body="Updated CLI check ruling.",
    )
    a1 = _row(
        3,
        "Amend preflight check timeout",
        "2026-12-07",
        state="open",
        scope=["factory/cli"],
        basis=["operator-chat-2026-12-07"],
        links={"amends": ["decision:2"]},
        body="Timeout amendment for CLI check.",
    )
    e1 = _row(
        4,
        "Global logging policy",
        "2026-11-15",
        scope=[],
        basis=["operator-chat-2026-11-15"],
        body="Applies across all scopes.",
    )
    r3 = _row(
        5,
        "Superseded by inaccessible decision",
        "2026-11-25",
        status="superseded",
        scope=["factory/cli"],
        basis=["operator-chat-2026-11-25"],
        links={"superseded_by": ["decision:999"]},
        body="Successor is outside the authorized snapshot.",
    )
    rows = [r1, r2, a1, e1, r3]

    early = search_decisions(
        rows,
        scope=("factory/cli/src",),
        context=DecisionContext(as_of=date(2026, 12, 1), index_age=12.5),
    )
    assert early["index_age"] == 12.5
    early_by_id = {m["id"]: m for m in early["matches"]}
    assert set(early_by_id) == {"decision:1", "decision:4", "decision:5"}
    assert early_by_id["decision:1"]["validity"] == "valid"
    assert early_by_id["decision:1"]["issue_state"] == "closed"
    assert early_by_id["decision:1"]["authority"] == "operator"
    assert early_by_id["decision:4"]["validity"] == "valid"
    assert early_by_id["decision:5"]["authority"] == "unknown"
    assert early_by_id["decision:5"]["missing_endpoints"] == ["decision:999"]

    late = search_decisions(
        rows,
        scope=("factory/cli/src",),
        context=DecisionContext(as_of=date(2026, 12, 10), index_age=12.5),
    )
    late_by_id = {m["id"]: m for m in late["matches"]}
    assert "decision:1" not in late_by_id
    assert "decision:2" in late_by_id
    assert late_by_id["decision:2"]["validity"] == "amended"
    assert late_by_id["decision:2"]["superseded_from"] == ["decision:1"]
    assert [a["id"] for a in late_by_id["decision:2"]["amendments"]] == ["decision:3"]
    assert late_by_id["decision:4"]["validity"] == "valid"
    assert late_by_id["decision:5"]["authority"] == "unknown"


def test_ac1_ac2_ac3_search_cap_zero_matches_and_history() -> None:
    rows = [
        _row(
            i,
            f"Cache policy {i}",
            "2026-12-01",
            body="SQLite cache retention rule.",
            comments=[{"id": f"c{i}", "body": "Approved.", "updatedAt": "2026-12-01"}],
        )
        for i in range(1, 15)
    ]

    found = search_decisions(
        rows, query="SQLite cache", context=DecisionContext(as_of=date(2026, 12, 2))
    )
    assert found["count"] == 10
    assert len(found["matches"]) == 10
    assert "history" not in found["matches"][0]

    with_history = search_decisions(
        rows,
        query="SQLite cache",
        context=DecisionContext(as_of=date(2026, 12, 2), include_history=True),
    )
    assert "history" in with_history["matches"][0]
    assert with_history["matches"][0]["history"]["comments"][0]["id"] == "c1"

    empty = search_decisions(
        rows,
        query="nonexistent-term-xyz",
        context=DecisionContext(as_of=date(2026, 12, 2)),
    )
    assert empty["count"] == 0
    assert empty["matches"] == []
    assert empty["status"] == "no_matches"
    assert empty["message"] == "no matching decisions"
