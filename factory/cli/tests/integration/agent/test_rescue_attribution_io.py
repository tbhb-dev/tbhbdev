"""Rescue commits are signed and name their maker, and published branches stay."""

import os
import subprocess
from typing import TYPE_CHECKING
lazy from pathlib import Path

import pytest

from tbhbdev.agent import rescue, runfiles
from tbhbdev.agent.model import Profile
from tbhbdev.agent.run_host import completion
from tbhbdev.guard import pre_push_guard
from tbhbdev.pull_request import attribution as pr_attribution
from tbhbdev.pull_request.draft import Checked
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    checkout_run,
    commit,
    git,
    host_settings,
    repository,
    run_request,
)
from tbhbdev.testing.builders.pr_draft_samples import H
from tbhbdev.testing.cue import use_cue

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture, MockType

PRIVATE_CONFIG = (
    '[extend]\npath = ".gitleaks.toml"\n\n'
    '[[rules]]\nid = "tbhb-private-canary"\nregex = "test-canary"\n'
)
REF = "refs/heads/agent/lost-run"
BRANCH = "agent/example"
OWN_REF = f"refs/heads/{BRANCH}"
START_REF = "refs/heads/topic"


def signing_key(root: Path, mocker: MockerFixture) -> str:
    """Make the account's key, and accept its signatures on the host."""
    key = root / "agent-key"
    keygen = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)]
    subprocess.run(keygen, check=True, capture_output=True)
    mocker.patch.object(
        pre_push_guard,
        "agent_fingerprint",
        autospec=True,
        return_value=pre_push_guard.key_fingerprint(f"{key}.pub"),
    )
    return key.read_text()


@pytest.fixture
def host(tmp_path: Path, mocker: MockerFixture) -> tuple[Path, Path, str, str]:
    """A checkout with its origin, the scan policy and the account's key."""
    private = tmp_path / "private.toml"
    private.write_text(PRIVATE_CONFIG)
    mocker.patch.object(
        rescue.secret_scan, "private_config", autospec=True, return_value=private
    )
    workspace, upstream = repository(tmp_path)
    origin = tmp_path / "origin"
    (workspace / ".gitleaks.toml").touch()
    base = commit(workspace, "configure scan")
    git(workspace, "push", "origin", "main")
    original = rescue.push.remote_git

    def local(path: Path, *args: str, token: str | None = None) -> str:
        args = tuple(str(origin) if arg.startswith("https://") else arg for arg in args)
        return original(path, *args, token=token)

    mocker.patch.object(rescue.push, "remote_git", autospec=True, side_effect=local)
    mocker.patch.object(
        rescue.credentials, "github_token", autospec=True, return_value="tok"
    )
    mocker.patch.object(
        host_tools, "search", autospec=True, return_value=os.environ["PATH"]
    )
    signing = signing_key(tmp_path, mocker)
    mocker.patch.object(
        pre_push_guard, "public_keys", autospec=True, side_effect=OSError
    )
    return workspace, upstream, base, signing


@pytest.mark.parametrize("mode", ["dirty", "pending merge"])
def test_rescued_run_finished_on_another_provider_lists_both_makers(
    host: tuple[Path, Path, str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    mode: str,
) -> None:
    use_cue(mocker)
    workspace, upstream, base, signing = host
    origin = tmp_path / "origin"
    git(workspace, "switch", "-c", "agent/lost-run")

    if mode == "pending merge":
        git(upstream, "pull", "--ff-only")
        (upstream / "upstream.txt").write_text("main change\n")
        main_tip = commit(upstream, "advance main")
        git(upstream, "push", "origin", "main")
        git(workspace, "fetch", "origin", "main")
        merge_cfg = ("-c", "user.name=Rescue", "-c", "user.email=rescue@example.com")
        git(workspace, *merge_cfg, "merge", "--no-commit", "--no-ff", main_tip)
    else:
        (workspace / "lost.txt").write_text("unfinished work\n")

    request = run_request(
        repo="tbhb-dev/example-repo",
        harness="claude",
        model="claude-opus-5-5",
        effort="high",
        claude_profile="primary",
        reason="swift-macos",
        profile=Profile.BUILD.value,
    )
    files = runfiles.RunFiles(tmp_path / "runs", "lost-run")
    files.write("base", base)
    run = mocker.create_autospec(rescue.Run, instance=True)
    run.files = files
    run.request = request
    run.settings = host_settings()

    assert rescue.publish(run, workspace, signing=signing) == "published"
    tip = git(origin, "rev-parse", REF)
    rescue_message = git(workspace, "show", "-s", "--format=%B", tip)
    assert "harness=claude-code;model=anthropic:claude-opus-5-5;" in rescue_message

    codex_session = f"{H}{'c' * 16}"
    codex_trailer = (
        f"LLM effort=medium;harness=codex:0.171.0;model=openai:gpt-6.2-sol;"
        f"session={codex_session};surface=cli"
    )
    (workspace / "finish.txt").write_text("finished\n")
    commit(workspace, f"fix: finish rescued work\n\nGenerated-by: {codex_trailer}")
    monkeypatch.chdir(workspace)
    checked = Checked(
        [],
        "fix: finish rescued work",
        [
            "# fix: finish rescued work",
            "",
            "## Why",
            "",
            "w",
            "",
            "## Behavior change",
            "",
            "b",
            "",
            "## Verification",
            "",
            "v",
        ],
    )
    body = pr_attribution.description(
        checked, {}, pr_attribution.branch_trailers("main")
    )
    makers = [line for line in body.splitlines() if line.startswith("Generated-by: ")]
    assert len(makers) == 2
    assert any(
        "harness=claude-code;model=anthropic:claude-opus-5-5;" in m for m in makers
    )
    assert any(
        f"harness=codex:0.171.0;model=openai:gpt-6.2-sol;part=build;session={codex_session}"
        in m
        for m in makers
    )


def signed_commit(workspace: Path, name: str) -> str:
    """Commit a new file as the run does: signed, under the agent identity."""
    (workspace / name).write_text("work\n")
    git(workspace, "add", name)
    env = dict(os.environ) | pre_push_guard.agent_identity_env()
    key = workspace.parent / "agent-key"
    signing = ("-c", "gpg.format=ssh", "-c", f"user.signingkey={key}")
    git(workspace, *signing, "commit", "-qS", "-m", "fix: finish work", env=env)
    return git(workspace, "rev-parse", "HEAD")


def end_run(
    workspace: Path,
    base: str,
    signing: str | None,
    *,
    mocker: MockerFixture,
    start_ref: str | None = None,
) -> tuple[runfiles.RunFiles, MockType]:
    """End a timed out run through the launcher's completion."""
    run, ready = checkout_run(workspace, start_ref=start_ref, signing=signing)
    run.files.write("launched", "\n")
    run.files.write("base", base)
    # A run that pushed its branch has recorded it.
    if git(workspace.parent / "origin", "for-each-ref", OWN_REF):
        run.files.write("branch", BRANCH)
    record = mocker.patch.object(
        completion.publication, "record_pull_request", autospec=True
    )
    assert completion.finish(run, ready, None, 124) == 124
    return run.files, record


@pytest.mark.parametrize("change", ["unpublished", "published", "start ref"])
def test_every_commit_on_a_rescued_branch_is_signed(
    host: tuple[Path, Path, str, str], mocker: MockerFixture, change: str
) -> None:
    workspace, _, base, signing = host
    origin = workspace.parent / "origin"
    start_ref = START_REF if change == "start ref" else None
    own = start_ref or OWN_REF
    git(workspace, "push", "origin", f"main:{START_REF}")
    git(workspace, "switch", "-c", BRANCH)
    if change == "published":
        signed_commit(workspace, "first")
        git(workspace, "push", "origin", BRANCH)
    before = git(origin, "for-each-ref", "--format=%(objectname)", own)
    signed_commit(workspace, "later")
    (workspace / "lost.txt").write_text("unfinished\n")

    files, record = end_run(
        workspace, base, signing, mocker=mocker, start_ref=start_ref
    )

    separate = change != "unpublished"
    rescued = f"{OWN_REF}.rescue" if separate else OWN_REF
    signers = workspace.parent / "signers"
    public = (workspace.parent / "agent-key.pub").read_text()
    signers.write_text(f"{pre_push_guard.AGENT_EMAIL} {public}")
    pushed = git(origin, "rev-list", f"main..{rescued}").split()
    assert len(pushed) == (3 if change == "published" else 2)
    for sha in pushed:
        allowed = f"gpg.ssh.allowedSignersFile={signers}"
        git(origin, "-c", allowed, "verify-commit", sha)
    assert git(origin, "show", f"{rescued}:lost.txt") == "unfinished"
    if separate:
        branch = own.removeprefix("refs/heads/")
        assert git(origin, "for-each-ref", "--format=%(objectname)", own) == before
        log = files.path("log").read_text()
        assert f"rescue to {BRANCH}.rescue; left {branch} unchanged" in log
        assert files.path("branch").read_text() == branch
        record.assert_called_once_with(mocker.ANY, branch)


def test_rescue_keeps_edits_that_undo_pushed_work(
    host: tuple[Path, Path, str, str], mocker: MockerFixture
) -> None:
    workspace, _, base, signing = host
    git(workspace, "switch", "-c", BRANCH)
    tip = signed_commit(workspace, "first")
    git(workspace, "push", "origin", BRANCH)
    (workspace / "first").unlink()

    end_run(workspace, base, signing, mocker=mocker)

    origin = workspace.parent / "origin"
    assert git(origin, "rev-parse", OWN_REF) == tip
    assert git(origin, "rev-parse", f"{OWN_REF}.rescue^") == tip
    assert not git(origin, "diff", "--name-only", base, f"{OWN_REF}.rescue")


def test_second_rescue_of_a_run_fast_forwards_its_rescue_branch(
    host: tuple[Path, Path, str, str], mocker: MockerFixture
) -> None:
    workspace, _, base, signing = host
    origin = workspace.parent / "origin"
    # The branch of another run, whose name ends like a rescue.
    other = f"{OWN_REF}-rescue"
    git(workspace, "push", "origin", f"main:{other}")
    git(workspace, "switch", "-c", BRANCH)
    tip = signed_commit(workspace, "first")
    git(workspace, "push", "origin", BRANCH)
    (workspace / "lost.txt").write_text("unfinished\n")
    _, record = end_run(workspace, base, signing, mocker=mocker)
    mocker.stop(record)
    earlier = git(origin, "rev-parse", f"{OWN_REF}.rescue")
    (workspace / "more.txt").write_text("more\n")

    files, _ = end_run(workspace, base, signing, mocker=mocker)

    assert git(origin, "rev-parse", f"{OWN_REF}.rescue^") == earlier
    assert git(origin, "show", f"{OWN_REF}.rescue:more.txt") == "more"
    assert git(origin, "rev-parse", OWN_REF) == tip
    assert git(origin, "rev-parse", other) == base
    assert files.path("publication").read_text().startswith("published rescue to ")


def test_diverged_rescue_branch_stays_and_the_result_names_the_clone(
    host: tuple[Path, Path, str, str], mocker: MockerFixture
) -> None:
    workspace, upstream, base, signing = host
    origin = workspace.parent / "origin"
    git(upstream, "pull", "--ff-only")
    (upstream / "other.txt").write_text("other\n")
    other = commit(upstream, "someone else's work")
    git(upstream, "push", "origin", f"HEAD:{OWN_REF}.rescue")
    git(workspace, "switch", "-c", BRANCH)
    git(workspace, "push", "origin", BRANCH)
    (workspace / "lost.txt").write_text("unfinished\n")

    files, _ = end_run(workspace, base, signing, mocker=mocker)

    assert git(origin, "rev-parse", f"{OWN_REF}.rescue") == other
    result = files.path("publication").read_text()
    assert result.startswith("kept local: could not publish the run branch: ")
    assert result.endswith(f"; work in {workspace}")


def test_unconfirmed_signing_agent_stop_keeps_the_published_rescue(
    host: tuple[Path, Path, str, str], mocker: MockerFixture
) -> None:
    workspace, _, base, signing = host
    git(workspace, "switch", "-c", BRANCH)
    (workspace / "lost.txt").write_text("unfinished\n")
    original = rescue.process_group.stop_started

    def denied(pid: int, grace: float, poll: Callable[[], int | None]) -> bool:
        original(pid, grace, poll)
        return False

    stop = mocker.patch.object(
        rescue.process_group, "stop_started", autospec=True, side_effect=denied
    )

    files, _ = end_run(workspace, base, signing, mocker=mocker)

    stop.assert_called()
    assert files.path("publication").read_text() == "published"
    assert git(workspace.parent / "origin", "show", f"{OWN_REF}:lost.txt")


def empty_the_agent(socket: str) -> None:
    ssh_add = [host_tools.resolve("ssh-add"), "-D"]
    env = dict(os.environ) | {"SSH_AUTH_SOCK": socket}
    subprocess.run(ssh_add, check=True, capture_output=True, env=env)


def lose_the_key_before_listing(mocker: MockerFixture) -> None:
    """Start the launcher's signing agent, then take its key away."""
    original = rescue.credentials.signing_agent

    def start(key: str, directory: Path, deadline: float) -> subprocess.Popen[bytes]:
        agent = original(key, directory, deadline)
        empty_the_agent(str(directory / "ssh.sock"))
        return agent

    mocker.patch.object(
        rescue.credentials, "signing_agent", autospec=True, side_effect=start
    )


def lose_the_key_before_commit(mocker: MockerFixture) -> None:
    """Take the key from the signing agent as Git starts the rescue commit."""
    original = rescue.push.history_git

    def run(
        directory: Path, *args: str, extra_env: dict[str, str] | None = None
    ) -> str:
        if "--gpg-sign" in args and extra_env is not None:
            empty_the_agent(extra_env["SSH_AUTH_SOCK"])
        return original(directory, *args, extra_env=extra_env)

    mocker.patch.object(rescue.push, "history_git", autospec=True, side_effect=run)


@pytest.mark.parametrize(
    "change",
    ["no key", "unusable key", "another key", "empty agent", "refused commit"],
)
def test_rescue_without_a_usable_key_keeps_work_on_the_host(
    host: tuple[Path, Path, str, str], mocker: MockerFixture, change: str
) -> None:
    workspace, _, base, signing = host
    git(workspace, "switch", "-c", BRANCH)
    signed_by = None if change == "no key" else "not a key\n"
    if change == "empty agent":
        signed_by = signing
        lose_the_key_before_listing(mocker)
    if change == "refused commit":
        signed_by = signing
        lose_the_key_before_commit(mocker)
    if change == "another key":
        other = workspace.parent / "other-key"
        keygen = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(other)]
        subprocess.run(keygen, check=True, capture_output=True)
        signed_by = other.read_text()
    (workspace / "work.txt").write_text("work\n")

    files, _ = end_run(workspace, base, signed_by, mocker=mocker)

    origin = workspace.parent / "origin"
    assert not git(origin, "for-each-ref", f"{OWN_REF}*")
    assert (workspace / "work.txt").read_text() == "work\n"
    result = files.path("publication").read_text()
    assert result.endswith(f"; work in {workspace}")
    if change == "another key":
        assert "lacks a valid agent signature" in result
        return
    assert result.startswith("kept local: cannot sign the rescue commit (")
    assert git(workspace, "rev-parse", "HEAD") == base
    assert not (workspace / ".git" / f"{OWN_REF}.lock").exists()
    # A refused commit comes after staging; the earlier failures come before it.
    staged = "A  work.txt" if change == "refused commit" else "?? work.txt"
    assert git(workspace, "status", "--porcelain") == staged
