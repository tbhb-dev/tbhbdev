"""Rehearsal of the issue writer switch."""

import json
lazy from pathlib import Path

lazy import pytest

from tbhbdev import cli

_INVENTORY = {"reader:list": "adapter", "writer:comment": "retirement"}
_SWITCH = [
    {"at": 0, "do": "stop_writer"},
    {"at": 1, "do": "arrive", "id": "late"},
    {"at": 2, "do": "arrive", "id": "late"},
    {"at": 3, "do": "drain"},
    {"at": 4, "do": "reconcile"},
    {"at": 5, "do": "advance"},
    {"at": 6, "do": "advance"},
    {"at": 7, "do": "claim", "id": "c1", "epoch": 1},
    {"at": 8, "do": "claim", "id": "c2", "epoch": 2},
    {"at": 9, "do": "close_note", "id": "n1", "epoch": 2},
]


def _freeze(cancel: int, restore: int, write: int) -> list[dict[str, object]]:
    return [
        {"at": 10, "do": "stop_writer"},
        {"at": 12, "do": "stop_writer"},
        {"at": 35, "do": "mismatch"},
        {"at": cancel, "do": "cancel"},
        {"at": restore, "do": "restore_lease"},
        {"at": write, "do": "source_write"},
        {"at": write + 1, "do": "source_write"},
    ]


def _run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    events: list[dict[str, object]],
    status: int,
    inventory: dict[str, object] = _INVENTORY,
) -> dict[str, object]:
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"inventory": inventory, "events": events}), "utf-8")
    assert cli.main(["issue", "rehearse", str(scenario)]) == status
    return json.loads(capsys.readouterr().out)


def test_advance_once_and_only_the_new_epoch_accepts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = _run(tmp_path, capsys, _SWITCH, 2)
    assert report["epoch"] == 2
    assert report["receipts"] == ["late"]
    assert report["accepted"] == ["claim c2 epoch 2", "close_note n1 epoch 2"]
    assert report["rejected"] == ["claim c1 epoch 1"]
    assert report["blocks"] == ["authority already advanced"]


def test_advance_waits_for_receipts_drain_and_reconcile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    events = [
        {"at": 1, "do": "arrive", "id": "late"},
        {"at": 2, "do": "reconcile"},
        {"at": 3, "do": "advance"},
    ]
    report = _run(tmp_path, capsys, events, 2, {"view:x": None, **_INVENTORY})
    assert report["advanced"] is False
    assert report["blocks"] == [
        "not ready: no receipt for ['view:x'], 1 undrained, reconciled=False",
        "view:x: no adapter or retirement receipt",
    ]


def test_arrival_after_reconcile_needs_a_fresh_reconcile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    events = [
        {"at": 1, "do": "reconcile"},
        {"at": 2, "do": "arrive", "id": "late"},
        {"at": 3, "do": "drain"},
        {"at": 4, "do": "advance"},
    ]
    report = _run(tmp_path, capsys, events, 2)
    assert report["receipts"] == ["late"]
    assert report["epoch"] == 1
    assert report["blocks"] == [
        "not ready: no receipt for [], 0 undrained, reconciled=False"
    ]
    events.insert(3, {"at": 3, "do": "reconcile"})
    fresh = _run(tmp_path, capsys, events, 0)
    assert fresh["epoch"] == 2
    assert fresh["blocks"] == []


def test_cancelled_freeze_restores_by_minute_30(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = _run(tmp_path, capsys, _freeze(35, 38, 39), 0)
    assert report["interruption"] == 28
    assert report["blocks"] == []
    late = _run(tmp_path, capsys, _freeze(36, 41, 42), 2)
    assert late["blocks"] == [
        "cancel at minute 26 > 25",
        "first source write at minute 32 > 30",
        "lease restore at minute 31 > 30",
    ]
    unrestored = _run(tmp_path, capsys, _freeze(35, 38, 39)[:3], 2)
    assert unrestored["blocks"] == [
        "no cancel after the freeze",
        "no first source write after the freeze",
        "no lease restore after the freeze",
    ]


def test_mismatch_blocks_advance_and_unknown_event_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    events = [
        {"at": 1, "do": "mismatch"},
        {"at": 2, "do": "advance"},
        {"at": 3, "do": "nope"},
    ]
    blocks = _run(tmp_path, capsys, events, 2)["blocks"]
    assert "freeze was cancelled or mismatched" in blocks
    assert "bad scenario event: ValueError(\"unknown event 'nope'\")" in blocks
