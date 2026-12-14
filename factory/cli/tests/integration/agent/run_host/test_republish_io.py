"""Exercise moved-start-ref republication with real Git, ssh-agent, and Gitleaks."""

import dataclasses
import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from run_host_fixtures import HOST_FIXTURES, preparation

from tbhbdev.agent import credentials, process_group, push, rescue
from tbhbdev.agent.run_host import execution, harness, preflight, publication
from tbhbdev.guard import pre_push_guard as guard
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    git,
    make_run,
    repository,
)

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.agent.run_host import state

__all__ = ["pytestmark"]
pytestmark = HOST_FIXTURES

BRANCH, START_REF = "agent/example", "refs/heads/topic"
# A stand-in for the host's private gitleaks config: it extends the committed
# config and defines the canary rule that marks it as the private one.
PRIVATE_CONFIG = """[extend]
path = ".gitleaks.toml"

[[rules]]
id = "tbhb-private-canary"
description = "Test canary"
regex = '''test-canary-[0-9a-f]{16}'''
"""

# One repository rule, which no scan keeps, and one host rule, which a scan of a
# private repository drops.
RULES_BEYOND_ONE = """
[[rules]]
id = "private-repo-1"
regex = '''repo-x'''

[[rules]]
id = "tailnet-host-1"
regex = '''host-x'''
"""
MISSING = "push failed: run never pushed"
CONFLICT_LOG = f"republish: conflict, published to {BRANCH}\n"
KEPT_LOG = "publication: kept local: secret scan found a secret in commit "
FOUND_LOG = "republish: kept local: secret scan found a secret in commit "
RESCUE_LOG = "fault publication: kept local: start ref moved\n"


def agent_commit(repo: Path, key: Path | None, msg: str) -> str:
    git(repo, "add", ".")
    who = {"NAME": "tbhb.dev Agent", "EMAIL": guard.AGENT_EMAIL}
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    for r in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{r}_{k}": v for k, v in who.items()}
    env.pop("SSH_AUTH_SOCK", None)
    cfg = ["core.hooksPath=/dev/null"]
    cfg += ["gpg.format=ssh", f"user.signingkey={key}"] if key else []
    opts = [x for item in cfg for x in ("-c", item)]
    git(repo, *opts, "commit", "-S" if key else "--no-gpg-sign", "-qm", msg, env=env)
    return git(repo, "rev-parse", "HEAD")


def build_repo(tmp_path: Path, case: str) -> tuple[Path, Path, Path, str, str, str]:
    seed, ws = repository(tmp_path / "repo")
    origin = tmp_path / "repo" / "origin"
    (seed / ".gitleaks.toml").touch()
    base = commit(seed, "scan")
    ref = "refs/heads/main" if case == "protected" else START_REF
    git(seed, "push", "origin", "main")
    if case not in ("missing", "protected"):
        git(seed, "push", "origin", f"main:{ref}")
    git(ws, "fetch", "origin", "main")
    git(ws, "switch", "-c", BRANCH, base)
    moved = base
    if case not in ("unchanged", "unchanged_secret", "missing"):
        (seed / ("tracked" if case == "conflict" else "other.txt")).write_text("r\n")
        moved = commit(seed, "remote move")
        git(seed, "push", "origin", f"HEAD:{ref}")
    key = tmp_path / "k"
    cmd = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)]
    subprocess.run(cmd, check=True, capture_output=True)
    pub = Path(os.environ["HOME"]) / guard.AGENT_KEY
    pub.parent.mkdir(parents=True, exist_ok=True)
    pub.write_text(key.with_suffix(".pub").read_text())
    if case == "rewritten":
        git(ws, "reset", "--hard", "HEAD^")
    name = "tracked" if case == "conflict" else "run.txt"
    text = (
        "run\n" if case == "conflict" else ("host-x\n" if "secret" in case else "ok\n")
    )
    (ws / name).write_text(text)
    head = agent_commit(ws, None if case == "unsigned_orig" else key, "agent fix")
    return origin, seed, ws, base, head, moved


@pytest.fixture
def scene(
    tmp_path: Path, mocker: MockerFixture, case: str
) -> tuple[state.Run, Path, str, str, list[str]]:
    private = tmp_path / "private.toml"
    private.write_text(PRIVATE_CONFIG + RULES_BEYOND_ONE)
    origin, seed, ws, base, head, moved = build_repo(tmp_path, case)
    no_sign = case in ("unsigned", "unsigned_orig")
    key_text = None if no_sign else (tmp_path / "k").read_text()
    ref = "refs/heads/main" if case == "protected" else START_REF
    run = make_run(tmp_path / "r", expect_commit=True, start_ref=ref, fetch_refs=[ref])
    prep = preparation(run)
    sock = str(run.tmpdir / "ssh.sock") if key_text else None
    paths = dataclasses.replace(prep.paths, worktree=str(ws), signing_socket=sock)
    delivery = credentials.Delivery({}, key_text, claude_profile=None)
    ready = dataclasses.replace(prep, paths=paths, delivery=delivery)

    def fake_push(*_args: object) -> int:
        if case in ("conflict", "unsigned", "second_refusal"):
            run.files.write("launched", "\n")
        run.files.write("base", base)
        run.files.write("head", head)
        return 0

    orig, twice = push.remote_git, False
    commands: list[str] = []

    def local_remote(path: Path, *args: str, token: str | None = None) -> str:
        nonlocal twice
        assert path != ws
        commands.extend(args[:1])
        if case == "second_refusal" and not twice and args and args[0] == "push":
            twice = True
            (seed / "third.txt").write_text("second\n")
            commit(seed, "second move")
            git(seed, "push", "origin", f"HEAD:{ref}")
        rewritten = tuple(str(origin) if a.startswith("https://") else a for a in args)
        return orig(path, *rewritten, token=token)

    def origin_contains(_run: object, commit: str) -> bool:
        tip = git(origin, "for-each-ref", "--format=%(objectname)", START_REF)
        return tip == commit

    patch = mocker.patch.object
    patch(rescue.secret_scan, "private_config", autospec=True, return_value=private)
    patch(guard, "public_keys", autospec=True, side_effect=OSError)
    patch(host_tools, "search", autospec=True, side_effect=lambda: os.environ["PATH"])
    patch(credentials, "github_token", autospec=True, return_value=None)
    patch(preflight, "preflight", autospec=True, return_value=None)
    patch(process_group, "prepare", autospec=True, return_value=ready)
    patch(harness, "run_harness", autospec=True, return_value=0)
    patch(credentials, "fresh_token", autospec=True, return_value=None)
    patch(publication, "origin_contains", autospec=True, side_effect=origin_contains)
    patch(publication, "read_pull_number", autospec=True, return_value="1")
    patch(push, "run", autospec=True, side_effect=fake_push)
    patch(push, "remote_git", autospec=True, side_effect=local_remote)
    return run, origin, head, moved, commands


@pytest.mark.parametrize(
    ("case", "rc", "branch", "snippet"),
    [
        ("replay", 0, "topic", "republish: replayed onto "),
        ("conflict", 12, BRANCH, CONFLICT_LOG),
        ("unsigned", 12, BRANCH, CONFLICT_LOG),
        ("rewritten", 12, BRANCH, CONFLICT_LOG),
        ("unchanged", 0, "topic", ""),
        ("unchanged_secret", 9, None, KEPT_LOG),
        ("secret", 9, None, FOUND_LOG),
        ("second_refusal", 9, None, RESCUE_LOG),
        ("missing", 9, None, "republish: kept local: start ref missing\n"),
        ("protected", 9, None, "republish: kept local: refs/heads/main:"),
        (
            "unsigned_orig",
            9,
            None,
            "republish: kept local: agent commit signature refused\n",
        ),
    ],
)
def test_republish(
    scene: tuple[state.Run, Path, str, str, list[str]],
    case: str,
    rc: int,
    branch: str | None,
    snippet: str,
) -> None:
    run, origin, head, moved, commands = scene
    assert execution.execute(run, "example") == rc
    assert run.files.path("exit_code").read_text() == f"{rc}\n"
    log_file = run.files.path("log")
    log = log_file.read_text() if log_file.exists() else ""
    assert snippet in log
    bp = run.files.path("branch")
    assert (bp.read_text() if bp.exists() else None) == branch
    if case == "replay":
        tip = git(origin, "rev-parse", START_REF)
        assert f"republish: replayed onto {moved[:12]} and pushed\n" in log
        assert tip != moved
        assert git(origin, "merge-base", moved, tip) == moved
        assert git(origin, "show", f"{tip}:run.txt") == "ok"
        assert git(origin, "show", f"{tip}:other.txt") == "r"
        keys = guard.SigningKeys()
        assert not guard.agent_commit_problems(START_REF, tip, [moved], keys, origin)
    elif case in ("conflict", "unsigned", "rewritten"):
        assert "fault publication:" not in log
        assert git(origin, "rev-parse", START_REF) == moved
        assert git(origin, "rev-parse", f"refs/heads/{BRANCH}") == head
    elif case == "unchanged":
        assert "republish:" not in log
        assert git(origin, "rev-parse", START_REF) == head
    elif case == "unchanged_secret":
        assert MISSING in log
        assert git(origin, "rev-parse", START_REF) == moved
        assert "push" not in commands
    else:
        assert not git(origin, "for-each-ref", f"refs/heads/{BRANCH}")
        if case == "secret":
            assert git(origin, "rev-parse", START_REF) == moved
        elif case == "second_refusal":
            assert "republish: kept local:" in log
            assert run.files.path("head").read_text().strip() == head
            assert commands.count("push") == 1
