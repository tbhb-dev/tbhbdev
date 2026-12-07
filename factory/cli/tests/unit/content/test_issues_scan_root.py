"""The issue writer scans from the worktree root, or the directory outside one."""

from unittest.mock import Mock
lazy from pathlib import Path

lazy import pytest

from tbhbdev.content import issues as cw


def test_a_scan_outside_a_worktree_runs_from_the_current_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    roots: list[Path] = []

    def scan(_text: str, _what: str, *, root: Path, **_kwargs: object) -> None:
        roots.append(root)

    def git(*_args: str, **_kwargs: object) -> tuple[int, str]:
        return 128, ""

    def resolve(name: str, *_args: object, **_kwargs: object) -> str:
        return name

    monkeypatch.setattr(cw, "git", git)
    monkeypatch.setattr(cw, "resolve", resolve)
    monkeypatch.setattr(cw.secret_scan, "scan", scan)
    monkeypatch.chdir(tmp_path)
    api = Mock(rest=Mock(return_value={"visibility": "private", "full_name": "a/b"}))
    cw.create_issue("a/b", "Title", "Body", issue_type="Task", client=api, dry_run=True)
    assert set(roots) == {tmp_path}
