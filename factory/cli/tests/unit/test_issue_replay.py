"""Replay of recorded pickup picks against the snapshot."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import cast

lazy import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cli
from tbhbdev.content import issue_pickup

_FIXTURE = Path(__file__).parent / "testdata" / "issue_pickup.json"


def _rows(count: int) -> list[dict[str, object]]:
    return [
        {
            "address": f"example/demo#{number}",
            "repo": "example/demo",
            "body": f"Touches: file{number}",
            "fields": {"ID": f"i{number}", "Readiness": "Ready", "Work status": "Todo"},
            "state": "open",
            "graph": {"parent": None, "blocked_by": []},
        }
        for number in range(1, count + 1)
    ]


def test_replay_blocks_the_switch_on_any_difference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    context = json.loads(_FIXTURE.read_text(encoding="utf-8"))["context"]
    context["plans"] = [
        {
            "id": "p",
            "active": True,
            "priority": 1,
            "slots": 60,
            "issues": [f"i{n}" for n in range(1, 61)],
        }
    ]
    context["watcher_history"] = []
    rows = _rows(60)
    snapshot = SimpleNamespace(rows={"issue": rows}, age_seconds=10)
    store = SimpleNamespace(run_snapshot=lambda *_args, **_kw: snapshot)
    mocker.patch.object(
        issue_pickup, "IssueSnapshotStore", autospec=True, return_value=store
    )
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    plan, saved = tmp_path / "plans.json", tmp_path / "recorded.json"
    plan.write_text(json.dumps(context), encoding="utf-8")
    pickup = ["issue", "pickup", str(plan), "--repo", "example/demo", "--snapshot"]
    assert cli.main(pickup) == 0
    recorded = capsys.readouterr().out
    saved.write_text(recorded, encoding="utf-8")
    replay = ["issue", "replay", str(plan), str(saved), "--repo", "example/demo"]

    def report(status: int, *options: str) -> dict[str, object]:
        assert cli.main([*replay, *options]) == status
        return json.loads(capsys.readouterr().out)

    assert report(0) == {"picks": 60, "differences": [], "problems": []}

    rows[0]["state"] = "closed"
    changed = report(2)
    first, second, third = cast("list[str]", changed["differences"])
    assert (
        first
        == "i1: reasons [] != ['issue needs an ID and must be open, Ready and Todo']"
    )
    assert second == "i1: selected_plan 'p' != None"
    assert third.startswith("selected ['i1', 'i2'")
    rows[0]["state"] = "open"

    blank = {**json.loads(recorded), "issues": [], "selected": []}
    saved.write_text(json.dumps(blank), "utf-8")
    assert report(2)["problems"] == ["only 0 picks recorded; need 50"]
    saved.write_text(json.dumps({**json.loads(recorded), "issues": []}), "utf-8")
    assert report(2)["picks"] == 60
    saved.write_text(json.dumps(blank), "utf-8")
    short = cast("list[str]", report(2, "--min-picks", "0")["differences"])
    assert short[0].endswith("missing from record")

    refused = {**json.loads(recorded), "selected": []}
    saved.write_text(json.dumps(refused), "utf-8")
    assert report(2)["problems"] == ["only 0 picks recorded; need 50"]


def test_replay_applies_the_filter_the_pickup_used(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    context = json.loads(_FIXTURE.read_text(encoding="utf-8"))["context"]
    context["plans"] = [
        {
            "id": "p",
            "active": True,
            "priority": 1,
            "slots": 60,
            "issues": [f"i{n}" for n in range(1, 61)],
        },
        {"id": "q", "active": True, "priority": 2, "slots": 1, "issues": ["i61"]},
    ]
    context["watcher_history"] = []
    snapshot = SimpleNamespace(rows={"issue": _rows(61)}, age_seconds=10)
    store = SimpleNamespace(run_snapshot=lambda *_args, **_kw: snapshot)
    mocker.patch.object(
        issue_pickup, "IssueSnapshotStore", autospec=True, return_value=store
    )
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    plan, saved = tmp_path / "plans.json", tmp_path / "recorded.json"
    plan.write_text(json.dumps(context), encoding="utf-8")
    base = ["--repo", "example/demo"]
    assert (
        cli.main(["issue", "pickup", str(plan), *base, "--snapshot", "--plan", "p"])
        == 0
    )
    saved.write_text(capsys.readouterr().out, encoding="utf-8")
    replay = ["issue", "replay", str(plan), str(saved), *base]

    assert cli.main(replay) == 2
    unfiltered = json.loads(capsys.readouterr().out)
    assert "i61: missing from record" in unfiltered["differences"]
    assert cli.main([*replay, "--plan", "p"]) == 0
    assert json.loads(capsys.readouterr().out)["differences"] == []
