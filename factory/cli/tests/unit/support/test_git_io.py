"""Tests for Git origin detection and hook payload input."""

import io
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.support import git as git_repo
from tbhbdev.support import hook_input
from tbhbdev.testing.builders.origin_urls import OTHER_URLS, TBHB_DEV_URLS

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.mark.parametrize("url", TBHB_DEV_URLS)
def test_tbhb_dev_urls(url: str) -> None:
    assert git_repo.is_tbhb_dev_url(url)


@pytest.mark.parametrize("url", OTHER_URLS)
def test_other_urls(url: str) -> None:
    assert not git_repo.is_tbhb_dev_url(url)


def init(path: Path, origin: str | None) -> Path:
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if origin is not None:
        subprocess.run(
            ["git", "-C", str(path), "remote", "add", "origin", origin], check=True
        )
    return path


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "T")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")


def test_git(tmp_path: Path) -> None:
    assert git_repo.git("--version")[0] == 0
    assert git_repo.git("--version")[1].startswith("git version ")
    assert not git_repo.git("--version")[1].endswith("\n")
    assert git_repo.git("rev-parse", cwd=tmp_path)[0] == 128
    assert git_repo.git("--version", cwd=tmp_path / "missing") == (128, "")


def test_hardened_env_keeps_only_home_lang_and_the_given_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANG", "C")
    monkeypatch.setenv("SECRET_VALUE", "x")
    env = git_repo.hardened_env("/usr/bin")
    assert env["PATH"] == "/usr/bin"
    assert env["LANG"] == "C"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert "SECRET_VALUE" not in env


def test_run_git_runs_in_the_clone_with_the_hardened_env(tmp_path: Path) -> None:
    clone = tmp_path / "clone"
    clone.mkdir()
    init_output = git_repo.run_git(
        clone, "init", "-q", executable="git", path="/usr/bin"
    )
    assert init_output == ""
    bare = git_repo.run_git(
        clone, "rev-parse", "--is-bare-repository", executable="git", path="/usr/bin"
    )
    assert bare == "true"


def test_in_tbhb_dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ours = init(tmp_path / "ours", "https://github.com/tbhb-dev/x")
    assert git_repo.in_tbhb_dev(ours)
    (ours / "sub").mkdir()
    assert git_repo.in_tbhb_dev(ours / "sub")
    monkeypatch.chdir(ours / "sub")
    assert git_repo.in_tbhb_dev()
    assert not git_repo.in_tbhb_dev(init(tmp_path / "theirs", "git@github.com:a/x"))
    assert not git_repo.in_tbhb_dev(init(tmp_path / "none", None))
    (tmp_path / "plain").mkdir()
    assert not git_repo.in_tbhb_dev(tmp_path / "plain")
    assert not git_repo.in_tbhb_dev(tmp_path / "missing")


def test_in_tbhb_dev_reads_the_push_url(tmp_path: Path) -> None:
    run = init(tmp_path / "run", str(tmp_path / "mirror.git"))
    assert not git_repo.in_tbhb_dev(run)
    subprocess.run(
        [
            "git",
            "-C",
            str(run),
            "config",
            "remote.origin.pushurl",
            "https://github.com/tbhb-dev/x.git",
        ],
        check=True,
    )
    assert git_repo.in_tbhb_dev(run)


def test_in_tbhb_dev_in_a_linked_worktree(tmp_path: Path) -> None:
    ours = init(tmp_path / "ours", "git@github.com:tbhb-dev/x.git")
    # -c outranks the config files and any GIT_CONFIG_* the session sets, so
    # a host that signs commits with a key this test can't reach still passes.
    subprocess.run(
        [
            *("git", "-C", str(ours), "-c", "commit.gpgsign=false"),
            *("commit", "-q", "--allow-empty", "-m", "x"),
        ],
        check=True,
    )
    tree = tmp_path / "tree"
    subprocess.run(
        ["git", "-C", str(ours), "worktree", "add", "-q", str(tree)], check=True
    )
    assert git_repo.in_tbhb_dev(tree)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"cwd": "/a"}, Path("/a")),
        ({"cwd": "/a", "workspacePaths": ["/b"]}, Path("/a")),
        ({"cwd": "", "workspacePaths": ["/b", "/c"]}, Path("/b")),
        ({"cwd": 3, "workspacePaths": ["/b"]}, Path("/b")),
        ({"workspacePaths": []}, None),
        ({"workspacePaths": [""]}, None),
        ({"workspacePaths": [3]}, None),
        ({"workspacePaths": "/b"}, None),
        ({}, None),
    ],
)
def test_hook_cwd(data: dict[str, object], expected: Path | None) -> None:
    assert hook_input.hook_cwd(data) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ("", {}),
        ("not json", {}),
        ("[1]", {}),
        ("null", {}),
    ],
)
def test_read_hook_stdin(
    mocker: MockerFixture, text: str, expected: dict[str, object]
) -> None:
    mocker.patch.object(sys, "stdin", autospec=False, new=io.StringIO(text))
    assert hook_input.read_hook_stdin() == expected
