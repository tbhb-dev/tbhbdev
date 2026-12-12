"""Tests for the install supervisor."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.install import supervise

if TYPE_CHECKING:
    from pathlib import Path

ONE_ROUND = """#!/bin/sh
echo "$1 $(basename "$(dirname "$(dirname "$(readlink "$0")")")")" >> "$HOME/passes"
count=$(wc -l < "$HOME/passes")
test "$count" -lt "$STOP_AFTER" || exit 3
"""


def build(home: Path, name: str, source: str = ONE_ROUND) -> Path:
    entry = home / "builds" / name / "bin/tbhbdev"
    entry.parent.mkdir(parents=True)
    entry.write_text(source)
    entry.chmod(0o755)
    return entry


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("STOP_AFTER", "3")
    (tmp_path / ".local/bin").mkdir(parents=True)
    return tmp_path


def test_each_pass_runs_the_install_live_when_it_starts(home: Path) -> None:
    live = home / ".local/bin/tbhbdev"
    new = build(home, "new")
    # The first pass swaps the live link while it runs and still finishes.
    live.symlink_to(build(home, "first", ONE_ROUND + f'ln -sf "{new}" "{live}"\n'))
    assert supervise.run(["loop"], interval=0) == 3
    passes = (home / "passes").read_text().splitlines()
    assert passes == ["loop first", "loop new", "loop new"]


def test_a_changed_install_is_reported_between_passes(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = home / ".local/bin/tbhbdev"
    new = build(home, "new")
    live.symlink_to(build(home, "old", ONE_ROUND + f'ln -sf "{new}" "{live}"\n'))
    assert supervise.run(["loop"], interval=0) == 3
    old, new_entry = (f"{home}/builds/{name}/bin/tbhbdev" for name in ("old", "new"))
    assert capsys.readouterr().err == f"supervise: reload {old} -> {new_entry}\n"


def test_missing_install_stops_the_supervisor(home: Path) -> None:
    assert supervise.run(["loop"], interval=0) == 1
    assert list((home / ".local/bin").iterdir()) == []
