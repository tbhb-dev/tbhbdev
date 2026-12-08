"""Tests for the release gate: stale pins, mismatched commits, incomplete drafts."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev.install import release_gate
from tbhbdev.install.model import InstallError

if TYPE_CHECKING:
    from pathlib import Path

COMMIT = "a" * 40
OTHER = "b" * 40
VERSION = "0.1.0"
SIZES = dict.fromkeys(sorted(release_gate.ASSETS), 7)


def rows(**changes: object) -> list[dict[str, object]]:
    return [
        {"name": n, "size": s, "state": "uploaded", **changes} for n, s in SIZES.items()
    ]


def draft(**changes: object) -> dict[str, object]:
    return {"isDraft": True, "targetCommitish": COMMIT, "assets": rows(), **changes}


def gate(
    version: str = VERSION,
    tag: str | None = None,
    release: dict[str, object] | None = None,
) -> str:
    return release_gate.check(version, COMMIT, SIZES, tag, release)


def test_a_stale_pin_fails() -> None:
    with pytest.raises(InstallError, match="stale pin"):
        gate(version="0.1.1")


def test_a_tag_on_another_commit_fails() -> None:
    with pytest.raises(InstallError, match="tag is on"):
        gate(tag=OTHER)


def test_a_draft_for_another_commit_fails() -> None:
    with pytest.raises(InstallError, match="targets"):
        gate(release=draft(targetCommitish=OTHER))


@pytest.mark.parametrize(
    "change",
    [
        {"assets": []},
        {"assets": rows()[:-1]},
        {"assets": rows(size=1)},
        {"assets": rows(state="open")},
    ],
)
def test_an_incomplete_draft_fails(change: dict[str, object]) -> None:
    with pytest.raises(InstallError, match="incomplete"):
        gate(release=draft(**change))


@pytest.mark.parametrize(
    ("tag", "release", "state"),
    [
        (None, None, "new"),
        (COMMIT, draft(), "draft"),
        (COMMIT, draft(isDraft=False), "published"),
    ],
)
def test_a_retry_on_the_same_commit_passes(
    tag: str | None, release: dict[str, object] | None, state: str
) -> None:
    assert gate(tag=tag, release=release) == state


def test_main_reads_the_files_and_prints_the_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in SIZES:
        (tmp_path / name).write_bytes(b"1234567")
    (tmp_path / "release.json").write_text(json.dumps(draft()))
    argv = [VERSION, COMMIT, str(tmp_path), "--release", str(tmp_path / "release.json")]

    assert release_gate.main(argv) == 0
    assert capsys.readouterr().out == "draft\n"
    assert release_gate.main([*argv[:2], str(tmp_path / "missing")]) == 1
    assert "release gate" in capsys.readouterr().err
