"""Exercise rescuing one provider's run and finishing on another."""

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import rescue, runfiles
from tbhbdev.agent.model import Profile
from tbhbdev.guard import pre_push_guard
from tbhbdev.pull_request import attribution as pr_attribution
from tbhbdev.pull_request.draft import Checked
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    git,
    host_settings,
    repository,
    run_request,
)
from tbhbdev.testing.builders.pr_draft_samples import H
from tbhbdev.testing.cue import use_cue

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

PRIVATE_CONFIG = (
    '[extend]\npath = ".gitleaks.toml"\n\n'
    '[[rules]]\nid = "tbhb-private-canary"\nregex = "test-canary"\n'
)
REF = "refs/heads/agent/lost-run"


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


@pytest.mark.parametrize("mode", ["dirty", "pending merge"])
def test_rescued_run_finished_on_another_provider_lists_both_makers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    mode: str,
) -> None:
    use_cue(mocker)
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
    git(workspace, "switch", "-c", "agent/lost-run")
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
