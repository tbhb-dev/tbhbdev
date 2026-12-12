"""Rehearsal of undoing the issue writer switch."""

import json
lazy from pathlib import Path

import pytest

from tbhbdev import cli

_SAME = {"records": "a", "plans": "b", "picker": "c", "precedent": "d"}
_CEILING = 20
_EXPIRY = 15


def _undo(
    restore: dict[str, str], install_at: int, tail: list[dict[str, object]]
) -> list[dict[str, object]]:
    return [
        {"at": 0, "do": "write", "writer": "github", "epoch": 1, "id": "w0"},
        {"at": 1, "do": "fence", "writer": "vault"},
        {"at": 2, "do": "fence", "writer": "github"},
        {"at": 3, "do": "drain"},
        {"at": 4, "do": "export"},
        {"at": 5, "do": "restore", "digests": _SAME},
        {"at": 6, "do": "restore", "digests": restore},
        {"at": install_at, "do": "install"},
        *tail,
    ]


def _run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    events: list[dict[str, object]],
    status: int,
) -> dict[str, object]:
    scenario = tmp_path / "scenario.json"
    scenario.write_text(
        json.dumps(
            {
                "live": "github",
                "source": "vault",
                "ceiling": _CEILING,
                "expiry": _EXPIRY,
                "events": events,
            }
        ),
        "utf-8",
    )
    assert cli.main(["issue", "rehearse", "undo", str(scenario)]) == status
    return json.loads(capsys.readouterr().out)


def test_exact_agreement_installs_once_and_only_the_source_writer_edits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tail = [
        {"at": 9, "do": "install"},
        {"at": 10, "do": "write", "writer": "github", "epoch": 2, "id": "g1"},
        {"at": 11, "do": "write", "writer": "vault", "epoch": 1, "id": "v1"},
        {"at": 12, "do": "write", "writer": "vault", "epoch": 2, "id": "v2"},
    ]
    report = _run(tmp_path, capsys, _undo(_SAME, 8, tail), 2)
    assert report["outcome"] == "installed"
    assert report["epoch"] == 2
    assert report["authority"] == "vault"
    assert report["accepted"] == ["w0", "v2"]
    assert report["rejected"] == ["g1", "v1"]
    assert report["recovered"] == 11
    assert report["blocks"] == ["install after the undo ended"]


@pytest.mark.parametrize(
    ("restore", "install_at", "reason"),
    [
        ({**_SAME, "picker": "x"}, 8, "digest mismatch: ['picker']"),
        (_SAME, 17, "expired at minute 16 > 15"),
    ],
)
def test_mismatch_and_timeout_reopen_github_within_the_ceiling(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    restore: dict[str, str],
    install_at: int,
    reason: str,
) -> None:
    tail = [
        {"at": 18, "do": "reopen_github"},
        {"at": 19, "do": "write", "writer": "vault", "epoch": 2, "id": "v1"},
        {"at": 19, "do": "write", "writer": "github", "epoch": 2, "id": "g1"},
        {"at": 20, "do": "repair"},
    ]
    report = _run(tmp_path, capsys, _undo(restore, install_at, tail), 0)
    assert report["outcome"] == "reverted"
    assert report["reason"] == reason
    assert report["authority"] == "github"
    assert report["epoch"] == 2
    assert report["accepted"] == ["w0", "g1"]
    assert report["recovered"] == 18
    assert report["blocks"] == []


def test_slow_or_unready_undo_blocks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mismatch = {**_SAME, "plans": "x"}
    late = [
        {"at": 21, "do": "reopen_github"},
        {"at": 21, "do": "reopen_github"},
        {"at": 22, "do": "write", "writer": "github", "epoch": 2, "id": "g1"},
    ]
    blocks = _run(tmp_path, capsys, _undo(mismatch, 8, late), 2)["blocks"]
    assert blocks == [
        "recovered at minute 21 > 20",
        "reopen after the undo ended",
    ]
    early = [
        {"at": 0, "do": "restore", "digests": _SAME},
        {"at": 0, "do": "export"},
        {"at": 0, "do": "repair"},
        {"at": 0, "do": "install"},
        {"at": 1, "do": "fence", "writer": "vault"},
        {"at": 1, "do": "drain"},
        {"at": 1, "do": "nope"},
    ]
    blocks = _run(tmp_path, capsys, early, 2)["blocks"]
    assert "restore before export" in blocks
    assert "export before drain" in blocks
    assert "drain before both writers are fenced" in blocks
    assert "repair before GitHub writes reopen" in blocks
    assert "install needs two restores" in blocks
    assert any(b.startswith("bad scenario event") for b in blocks)
