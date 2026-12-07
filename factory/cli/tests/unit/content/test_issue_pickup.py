import json
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev.content import issue_pickup

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("merged", "selected"), [(False, ["b", "c"]), (True, ["a", "c"])]
)
def test_replay_plan_order(
    merged: bool,
    selected: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    context = {
        "id_map": {"first": "a", "second": "b", "third": "c", "old-run": "run"},
        "plans": [
            {
                "id": name,
                "active": True,
                "priority": priority,
                "slots": slots,
                "issues": issues,
                "other": "preserved",
            }
            for name, priority, slots, issues in (
                ("p", 1, 2, ["first", "second"]),
                ("q", 2, 1, ["third", "first"]),
            )
        ],
        "watcher_history": [
            {"issue": "old-run", "plan": "p", "active": True, "touches": ["running"]}
        ],
    }
    plan = tmp_path / "plans.json"
    original = json.dumps(context)
    plan.write_text(original, encoding="utf-8")
    rows = [
        {
            "address": f"example/demo#{number}",
            "repo": "example/demo",
            "body": f"Touches: {issue_id}",
            "fields": {"ID": issue_id, "Readiness": "Ready", "Work status": "Todo"}
            | ({"needs": ["example/demo#10"]} if issue_id == "a" else {}),
            "state": "closed" if issue_id == "done" else "open",
            "graph": {
                "parent": None,
                "blocked_by": ["example/demo#5"] if issue_id == "a" else [],
            },
        }
        for number, issue_id in enumerate(("a", "b", "c", "run", "done"), 1)
    ]
    snapshot = SimpleNamespace(rows={"issue": rows}, age_seconds=10)
    store = Mock()
    store.run_snapshot.return_value = snapshot
    monkeypatch.setattr(issue_pickup, "IssueSnapshotStore", Mock(return_value=store))
    monkeypatch.setattr(issue_pickup, "satisfied", Mock(return_value=merged))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    args = [str(plan), "--repo", "example/demo", "--snapshot"]

    assert issue_pickup.main(args, "tbhbdev issue") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["selected"] == selected
    by_id = {row["id"]: row for row in result["issues"]}
    assert by_id["a"]["memberships"] == [
        {"plan": "p", "rank": 1},
        {"plan": "q", "rank": 2},
    ]
    refused = by_id["b" if merged else "a"]["reasons"]
    assert refused == (
        ["plan p has no slots"]
        if merged
        else ["unmerged PR example/demo#10", "plan q has no slots"]
    )

    assert issue_pickup.main([*args, "--blocker", "done"], "tbhbdev issue") == 0
    assert [row["id"] for row in json.loads(capsys.readouterr().out)["issues"]] == ["a"]
    snapshot.age_seconds = 301
    assert issue_pickup.main(args, "tbhbdev issue") == 2
    result = json.loads(capsys.readouterr().out)
    assert result["selected"] == []
    assert result["problems"] == ["stale issue snapshot"]
    assert plan.read_text(encoding="utf-8") == original
