import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli

if TYPE_CHECKING:
    from pathlib import Path


def test_relations_audit_resolves_closed_and_archived_endpoints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = tmp_path / "snapshot.json"
    children = [
        {"id": f"child-{i}", "state": "open", "parent": "p100"} for i in range(100)
    ]
    payload = {
        "issues": [
            {"id": "p100", "state": "open"},
            *children,
            {
                "id": "open-1",
                "state": "open",
                "blocked_by": ["closed-1", "archived-1"],
                "parent": "plan-1",
            },
            {"id": "plan-1", "state": "open"},
            {"id": "closed-1", "state": "closed"},
            {"id": "archived-1", "state": "archived"},
        ]
    }
    snapshot.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["issue", "relations-audit", str(snapshot)]) == 0
    assert capsys.readouterr() == (f"Audited {len(payload['issues'])} issues.\n", "")


def test_relations_audit_reports_cycle_dangling_blocker_and_child_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = tmp_path / "snapshot.json"
    children = [
        {"id": f"child-{i}", "state": "open", "parent": "p101"} for i in range(101)
    ]
    payload = {
        "issues": [
            {"id": "p101", "state": "open"},
            *children,
            {"id": "c1", "state": "open", "blocked_by": ["c2"]},
            {"id": "c2", "state": "open", "blocked_by": ["c1", "c1"]},
            {"id": "d1", "state": "open", "blocked_by": ["missing-blocker"]},
        ]
    }
    snapshot.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["issue", "relations-audit", str(snapshot)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 3
    assert "Refused d1: unresolved blocker missing-blocker (count 1)" in lines
    assert "Refused c1: blocked-by cycle: c1 -> c2 -> c1 (count 1)" in lines
    assert "Refused p101: parent exceeds 100 children (count 101)" in lines


def test_relations_audit_reports_restricted_endpoints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = tmp_path / "snapshot.json"
    payload = {
        "issues": [
            {
                "id": "open-1",
                "state": "open",
                "blocked_by": ["secret-1"],
                "parent": "secret-2",
            },
            {"id": "secret-1", "state": "open", "restricted": True},
            {"id": "secret-2", "state": "closed", "restricted": True},
        ]
    }
    snapshot.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["issue", "relations-audit", str(snapshot)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "Refused open-1: restricted endpoint secret-1 (count 1)",
        "Refused open-1: restricted endpoint secret-2 (count 1)",
    ]


@pytest.mark.parametrize(
    "content",
    [
        None,
        "{not json",
        json.dumps({"incomplete": True, "issues": []}),
        json.dumps({"issues": "not-a-list"}),
        json.dumps({"issues": [{"id": "a"}, {"id": "a"}]}),
        json.dumps({"issues": [{"id": "a", "blocked_by": "bad"}]}),
        "[]",
        json.dumps({"issues": ["not-an-object"]}),
        json.dumps({"issues": [{}]}),
        json.dumps({"issues": [{"id": "a", "parent": 1}]}),
        json.dumps({"issues": [{"id": "a", "restricted": "yes"}]}),
        json.dumps({"issues": [{"id": "a", "blocked_by": [""]}]}),
    ],
)
def test_relations_audit_unreadable_snapshot_returns_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str | None
) -> None:
    snapshot = tmp_path / "snapshot.json"
    if content is not None:
        snapshot.write_text(content, encoding="utf-8")
    assert cli.main(["issue", "relations-audit", str(snapshot)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot read issue snapshot" in captured.err
