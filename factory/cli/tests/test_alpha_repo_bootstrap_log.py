# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for audit logging in tbhbdev alpha repo bootstrap."""

import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest
import test_alpha_repo_bootstrap as support
from test_alpha_repo_bootstrap import PROG, REPO, existing, gh_for, run

import tbhbdev.alpha.repo_bootstrap as rb

home = support.home
plugin = support.plugin

REAL_NOW = rb.now


@pytest.mark.usefixtures("plugin")
def test_the_log_is_private_and_appended_to(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    old = os.umask(0)
    try:
        gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
        assert run(capsys, "bootstrap", REPO)[0] == 0
        directory = home / ".local" / "state" / "tbhbdev"
        path = directory / "repo-bootstrap.jsonl"
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        rb_fake = gh_for(monkeypatch, repos={REPO: existing(has_projects=True)})
        assert run(capsys, "bootstrap", REPO)[0] == 0
        assert len(rb_fake.of("PATCH")) == 1
    finally:
        os.umask(old)
    lines = path.read_text().splitlines()
    assert len(lines) == 2
    assert [json.loads(line)["changed"] for line in lines] == [
        {"has_wiki": [True, False]},
        {"has_projects": [True, False]},
    ]
    assert path.read_text().endswith("\n")


@pytest.mark.usefixtures("plugin")
@pytest.mark.parametrize(
    ("dir_mode", "file_mode"),
    [
        (None, None),
        (0o755, None),
        (0o777, None),
        (0o700, None),
        (0o755, 0o644),
        (0o777, 0o666),
        (0o700, 0o644),
        (0o755, 0o600),
        (0o700, 0o600),
        (0o755, 0o640),
    ],
)
def test_an_existing_log_and_directory_are_tightened_not_only_new_ones(
    dir_mode: int | None,
    file_mode: int | None,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = home / ".local" / "state" / "tbhbdev"
    path = directory / "repo-bootstrap.jsonl"
    old = os.umask(0)
    try:
        if dir_mode is not None:
            directory.mkdir(parents=True)
            directory.chmod(dir_mode)
            if file_mode is not None:
                path.write_text('{"earlier": "line"}\n')
                path.chmod(file_mode)
        gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
        assert run(capsys, "bootstrap", REPO)[0] == 0
    finally:
        os.umask(old)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    lines = path.read_text().splitlines()
    assert len(lines) == (2 if file_mode is not None else 1)
    if file_mode is not None:
        assert json.loads(lines[0]) == {"earlier": "line"}
    assert json.loads(lines[-1])["repo"] == REPO


@pytest.mark.usefixtures("plugin")
def test_a_new_log_is_created_0600_and_in_append_mode(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opened: list[tuple[str, int, int]] = []
    real_open = os.open

    def spy(path: str | Path, flags: int, mode: int = 0o777, **kw: int) -> int:
        if str(path).endswith("repo-bootstrap.jsonl"):
            opened.append((str(path), flags, mode))
        return real_open(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", spy)
    gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
    assert run(capsys, "bootstrap", REPO)[0] == 0
    log = str(home / ".local" / "state" / "tbhbdev" / "repo-bootstrap.jsonl")
    assert opened == [(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)]


@pytest.mark.usefixtures("plugin")
def test_the_log_follows_xdg_state_home(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = home / "example-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
    assert run(capsys, "bootstrap", REPO)[0] == 0
    assert (state / "tbhbdev" / "repo-bootstrap.jsonl").is_file()
    assert not (home / ".local").exists()


def test_log_path_defaults_under_home(home: Path) -> None:
    assert (
        rb.log_path({})
        == home / ".local" / "state" / "tbhbdev" / "repo-bootstrap.jsonl"
    )
    assert rb.log_path({"XDG_STATE_HOME": ""}) == (
        home / ".local" / "state" / "tbhbdev" / "repo-bootstrap.jsonl"
    )
    assert rb.log_path({"XDG_STATE_HOME": "/example/s"}) == Path(
        "/example/s/tbhbdev/repo-bootstrap.jsonl"
    )


@pytest.mark.usefixtures("plugin")
def test_the_log_holds_no_token_environment_or_argv(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GH_TOKEN", "example-token-value")
    gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
    assert run(capsys, "bootstrap", REPO)[0] == 0
    path = home / ".local" / "state" / "tbhbdev" / "repo-bootstrap.jsonl"
    text = path.read_text()
    assert "example-token-value" not in text
    assert set(json.loads(text)) == {
        "v",
        "ts",
        "repo",
        "created",
        "changed",
        "verified",
    }


@pytest.mark.usefixtures("plugin")
def test_a_log_that_cannot_be_written_exits_1(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = home / "example-state"
    state.write_text("not a directory")
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    fake = gh_for(monkeypatch, repos={REPO: existing(has_wiki=True)})
    code, _, err = run(capsys, "bootstrap", REPO)
    assert code == 1
    assert err.startswith(f"{PROG}: ")
    assert err.count("\n") == 1
    # The update had already gone out when the log failed.
    assert len(fake.of("PATCH")) == 1
    assert fake.repos[REPO]["has_wiki"] is False


def test_now_is_utc_and_current() -> None:
    before = datetime.now(UTC)
    moment = REAL_NOW()
    assert moment.tzinfo is UTC
    assert before <= moment <= datetime.now(UTC)
