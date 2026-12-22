"""Rescue commits are signed, and a published branch stays unchanged."""

import os
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING
lazy from pathlib import Path

import httpx2
import integration.agent.test_rescue_io as shared
import pytest
from integration.agent.test_rescue_io import (
    BRANCH,
    OWN_SUBJECT,
    REF,
    START_REF,
    launched_run,
)

from tbhbdev.agent.run_host import completion
from tbhbdev.guard import pre_push_guard
from tbhbdev.testing.builders.agent_host_example import git

if TYPE_CHECKING:
    from pytest_mock import MockType

# Fixtures the shared module defines, bound here so pytest finds them.
agent_key = shared.agent_key
checkout = shared.checkout
pulls = shared.pulls


def signed_commit(workspace: Path, name: str, key: Path) -> str:
    """Commit a new file as the run does: signed, under the agent identity."""
    (workspace / name).write_text("work\n")
    git(workspace, "add", name)
    env = dict(os.environ)
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "Example"
        env[f"GIT_{role}_EMAIL"] = pre_push_guard.AGENT_EMAIL
    signing = ("-c", "gpg.format=ssh", "-c", f"user.signingkey={key}")
    git(workspace, *signing, "commit", "-qS", "-m", OWN_SUBJECT, env=env)
    return git(workspace, "rev-parse", "HEAD")


@pytest.mark.parametrize("change", ["unpublished", "published", "start ref"])
def test_every_commit_on_a_rescued_branch_is_signed(
    checkout: tuple[Path, str, MockType], agent_key: Path, change: str, pulls: MockType
) -> None:
    workspace, base, _ = checkout
    origin = workspace.parent / "origin"
    start_ref = START_REF if change == "start ref" else None
    run, ready = launched_run(workspace, base, start_ref=start_ref)
    own = start_ref or REF
    if change == "published":
        signed_commit(workspace, "first", agent_key)
        git(workspace, "push", "origin", REF)
        run.files.write("branch", BRANCH)
    before = git(origin, "for-each-ref", "--format=%(objectname)", own)
    signed_commit(workspace, "later", agent_key)
    (workspace / "tracked").write_text("unfinished\n")
    pulls.configure_mock(return_value=httpx2.Response(200, json=[{"number": 31}]))

    assert completion.finish(run, ready, None, 124) == 124

    separate = change != "unpublished"
    rescued = f"{REF}-rescue" if separate else REF
    signers = workspace.parent / "signers"
    public = Path(f"{agent_key}.pub").read_text()
    signers.write_text(f"{pre_push_guard.AGENT_EMAIL} {public}")
    pushed = git(origin, "rev-list", f"main..{rescued}").split()
    assert len(pushed) == (3 if change == "published" else 2)
    for sha in pushed:
        allowed = f"gpg.ssh.allowedSignersFile={signers}"
        git(origin, "-c", allowed, "verify-commit", sha)
    assert git(origin, "show", f"{rescued}:tracked") == "unfinished"
    log = run.files.path("log").read_text()
    if separate:
        branch = own.removeprefix("refs/heads/")
        assert git(origin, "for-each-ref", "--format=%(objectname)", own) == before
        assert f"rescue to {BRANCH}-rescue; left {branch} unchanged" in log
        assert run.files.path("branch").read_text() == branch
        assert run.files.path("pr").read_text() == "31"


@pytest.mark.parametrize("change", [""])
def test_rescue_keeps_edits_that_undo_pushed_work(
    checkout: tuple[Path, str, MockType], agent_key: Path
) -> None:
    workspace, base, _ = checkout
    run, ready = launched_run(workspace, base)
    tip = signed_commit(workspace, "first", agent_key)
    git(workspace, "push", "origin", REF)
    (workspace / "first").unlink()

    assert completion.finish(run, ready, None, 124) == 124

    origin = workspace.parent / "origin"
    assert git(origin, "rev-parse", REF) == tip
    assert git(origin, "rev-parse", f"{REF}-rescue^") == tip
    assert not git(origin, "diff", "--name-only", base, f"{REF}-rescue")


@pytest.mark.parametrize("change", ["no key", "unusable key", "another key"])
def test_rescue_without_a_usable_key_keeps_work_on_the_host(
    checkout: tuple[Path, str, MockType], change: str, pulls: MockType
) -> None:
    workspace, base, remote = checkout
    run, ready = launched_run(workspace, base)
    signed_by = None if change == "no key" else "not a key\n"
    if change == "another key":
        other = workspace.parent / "other-key"
        keygen = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(other)]
        subprocess.run(keygen, check=True, capture_output=True)
        signed_by = other.read_text()
    ready = replace(ready, delivery=replace(ready.delivery, signing=signed_by))
    (workspace / "work.txt").write_text("work\n")

    assert completion.finish(run, ready, None, 124) == 124

    assert not any(call.args[1] == "push" for call in remote.call_args_list)
    assert not git(workspace.parent / "origin", "for-each-ref", f"{REF}*")
    assert (workspace / "work.txt").read_text() == "work\n"
    assert pulls.call_args_list == []
    result = run.files.path("publication").read_text()
    if change == "another key":
        assert "lacks a valid agent signature" in result
        return
    assert result.startswith("kept local: cannot sign the rescue commit (")
    assert result.endswith(f"; work in {workspace}")
    assert git(workspace, "rev-parse", "HEAD") == base
    assert git(workspace, "status", "--porcelain") == "?? work.txt"
