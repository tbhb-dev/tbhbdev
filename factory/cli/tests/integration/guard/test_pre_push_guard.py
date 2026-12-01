# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check run-start signature exclusions with real Git commits."""

import subprocess
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev.guard import pre_push_guard as pg

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("start_commit", "signed", "refused"),
    [
        ("start", True, None),
        (None, True, "start"),
        ("", True, "start"),
        ("f" * 40, True, "start"),
        ("start", False, "head"),
    ],
)
def test_push_from_a_start_commit_ahead_of_tracking_main(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    start_commit: str | None,
    *,
    signed: bool,
    refused: str | None,
) -> None:
    def git(*args: str) -> str:
        code, out = pg.git(*pg.SAFE, *args)
        assert code == 0, args
        return out

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Agent")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", pg.AGENT_EMAIL)
    monkeypatch.setattr(pg.SigningKeys, "registered", set())
    monkeypatch.setattr(pg.preflight_gate, "check", Mock(return_value=""))
    monkeypatch.delenv(pg.RUN_START_REF_ENV, raising=False)
    git("init", "--quiet", "--object-format=sha1")
    git("commit", "--allow-empty", "--no-gpg-sign", "-m", "Tracked main")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("commit", "--allow-empty", "--no-gpg-sign", "-m", "Start of run")
    start = git("rev-parse", "HEAD")
    if signed:
        public_key = tmp_path / pg.AGENT_KEY
        public_key.parent.mkdir(parents=True)
        key = public_key.with_suffix("")
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
            check=True,
        )
        git("config", "gpg.format", "ssh")
        git("config", "user.signingkey", str(key))
    git(
        "commit", "--allow-empty", "-S" if signed else "--no-gpg-sign", "-m", "Run work"
    )
    head = git("rev-parse", "HEAD")
    if start_commit is None:
        monkeypatch.delenv("TBHBDEV_RUN_START_COMMIT", raising=False)
    else:
        monkeypatch.setenv(
            "TBHBDEV_RUN_START_COMMIT",
            start if start_commit == "start" else start_commit,
        )
    ref = "refs/heads/agent/example"
    problems = pg.push_problems(
        "origin", [f"HEAD {head} {ref} {'0' * 40}"], agent_push=True, run_name="example"
    )
    commit = {"start": start, "head": head}
    reason = "lacks a valid agent signature; push refused"
    assert problems == (
        [f"{ref}: agent commit {commit[refused]} {reason}"] if refused else []
    )
