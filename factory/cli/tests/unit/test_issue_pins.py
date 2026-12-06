import json
import sys
from types import SimpleNamespace
lazy from pathlib import Path

lazy import pytest

from tbhbdev import cli


class _Source:
    """A fake live read and credential for pinned snapshot tests."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.login = "reader-a"
        self.problems: list[str] = []
        self.rows = [self.row(number) for number in (1, 2, 3)]
        monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOTS", str(tmp_path / "pins.sqlite"))
        monkeypatch.setattr("tbhbdev.pull_request.close.gh", self.gh)
        monkeypatch.setattr("tbhbdev.content.issue_read.run_if_requested", self.read)

    @staticmethod
    def row(number: int, title: str = "Issue") -> dict[str, object]:
        return {
            "id": f"00000000-0000-4000-8000-00000000000{number}",
            "address": f"octo/demo#{number}",
            "state": "open",
            "title": f"{title} {number}",
            "body": "Body",
            "notes": [],
        }

    def gh(self, _argv: list[str]) -> SimpleNamespace:
        return SimpleNamespace(returncode=int(not self.login), stdout=self.login)

    def read(self, args: SimpleNamespace) -> int:
        assert (args.json, args.limit, args.cursor) == (True, None, 0)
        assert args.include == ["body", "fields", "relations", "notes", "runs"]
        result = {"complete": not self.problems, "problems": self.problems}
        result |= {"issues": self.rows, "next_cursor": None}
        sys.stdout.write(json.dumps(result))
        return 2 if self.problems else 0


def _pinned(
    capsys: pytest.CaptureFixture[str], *argv: str
) -> tuple[int, SimpleNamespace, str]:
    status = cli.main(["issue", "list", "--repo", "octo/demo", "--json", *argv])
    out = capsys.readouterr()
    page = json.loads(out.out or "{}", object_hook=lambda d: SimpleNamespace(**d))
    return status, page if out.out else SimpleNamespace(), out.err


def test_pinned_cursor_keeps_its_snapshot_through_an_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = _Source(monkeypatch, tmp_path)
    status, first, _ = _pinned(capsys, "--fresh", "--limit", "2")
    assert status == 0
    assert [row.title for row in first.issues] == ["Issue 1", "Issue 2"]
    cursor = str(first.next_cursor)

    source.rows = [source.row(1, "Edited"), *source.rows[1:], source.row(4)]
    _, edited, _ = _pinned(capsys, "--fresh", "--limit", "4")
    assert edited.issues[0].title == "Edited 1"
    assert edited.snapshot.id != first.snapshot.id

    status, rest, _ = _pinned(capsys, "--limit", "2", "--cursor", cursor)
    assert status == 0
    assert [row.title for row in rest.issues] == ["Issue 3"]
    assert rest.snapshot.id == first.snapshot.id
    assert rest.next_cursor is None

    source.login = "reader-b"
    status, nothing, error = _pinned(capsys, "--cursor", cursor)
    assert (status, nothing) == (1, SimpleNamespace())
    assert "cursor" in error
    source.login = "reader-a"
    status, nothing, error = _pinned(capsys, "--state", "open", "--cursor", cursor)
    assert (status, nothing) == (1, SimpleNamespace())
    assert "cursor" in error


def test_offline_read_serves_the_last_snapshot_until_access_is_revoked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = _Source(monkeypatch, tmp_path)
    assert _pinned(capsys, "--offline")[0] == 1
    assert _pinned(capsys, "--fresh")[0] == 0

    source.rows = []
    status, cached, _ = _pinned(capsys, "--offline")
    assert status == 0
    assert len(cached.issues) == 3
    assert cached.snapshot.age_seconds >= 0

    source.login = ""
    status, nothing, error = _pinned(capsys, "--offline")
    assert (status, nothing) == (1, SimpleNamespace())
    assert "credential" in error


def test_incomplete_read_is_never_published_or_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = _Source(monkeypatch, tmp_path)
    assert _pinned(capsys, "--snapshot")[0] == 0
    source.problems = ["octo/demo#2 notes: missing page"]
    status, nothing, error = _pinned(capsys, "--fresh")
    assert (status, nothing) == (2, SimpleNamespace())
    assert "missing page" in error
    assert len(_pinned(capsys, "--offline")[1].issues) == 3

    source.rows = []
    assert _pinned(capsys, "--fresh")[0] == 2
    status, nothing, error = _pinned(capsys, "--offline")
    assert (status, nothing) == (1, SimpleNamespace())
    assert "no complete snapshot" in error
