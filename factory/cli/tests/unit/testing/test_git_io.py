"""Tests for `tbhbdev.testing.git`."""

import subprocess
from typing import TYPE_CHECKING

import pytest

from tbhbdev.testing.git import git

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def host_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plant a host identity and config that the runner must not read."""
    (tmp_path / ".gitconfig").write_text("[user]\n\tname = Host\n\temail = h@x\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Host")


def test_commits_under_the_scratch_identity_not_the_host_one(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    git(tmp_path, "init", "-q", str(repo))

    git(repo, "commit", "--allow-empty", "-qm", "base")

    assert git(repo, "log", "-1", "--format=%an <%ae> %cn <%ce>") == (
        "test <test@example.invalid> test <test@example.invalid>"
    )


def test_returns_stripped_output_and_feeds_data_to_stdin(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")

    blob = git(tmp_path, "hash-object", "-w", "--stdin", data="example\n")

    assert git(tmp_path, "cat-file", "-p", blob) == "example"


def test_a_failing_command_raises(tmp_path: Path) -> None:
    with pytest.raises(subprocess.CalledProcessError):
        git(tmp_path, "rev-parse", "HEAD")


def test_a_date_the_test_exports_reaches_the_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00Z")
    git(tmp_path, "init", "-q")

    git(tmp_path, "commit", "--allow-empty", "-qm", "base")

    assert git(tmp_path, "log", "-1", "--format=%cI") == "2026-01-01T00:00:00+00:00"
