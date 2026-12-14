"""Check the identity prerequisites for posting headless reviews."""

import json
from pathlib import Path

import httpx2
import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.agent import credentials, review_post, runfiles
from tbhbdev.agent.model import Harness, RunPaths
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import state
from tbhbdev.identity.records import hx, sha256_64
from tbhbdev.support.model import LAUNCH_VERSION_ENV
from tbhbdev.testing.builders.agent_host_example import make_run

__all__ = ["pytestmark"]

pytestmark = pytest.mark.usefixtures("host_run")


@pytest.mark.parametrize(
    ("banner", "expected"),
    [
        ("2.1.333 (Claude Code)", {LAUNCH_VERSION_ENV: "2.1.333"}),
        ("1.5.25", {LAUNCH_VERSION_ENV: "1.5.25"}),
        ("codex-cli 0.171.0", {LAUNCH_VERSION_ENV: "0.171.0"}),
        ("no version here", {}),
    ],
)
def test_launch_version_is_read_from_the_harness_binary(
    tmp_path: Path, banner: str, expected: dict[str, str]
) -> None:
    binary = tmp_path / "harness"
    binary.write_text(f"#!/bin/sh\necho '{banner}'\n")
    binary.chmod(0o755)
    assert host_harness.launch_version(str(binary)) == expected


def test_launch_version_ignores_a_missing_binary(tmp_path: Path) -> None:
    missing = str(tmp_path / "absent")
    assert host_harness.launch_version(missing) == {}


@pytest.mark.parametrize(
    "configuration",
    [
        (Harness.CODEX, "gpt-6.2-sol", "codex"),
        (Harness.CLAUDE, "claude-opus-5-5", "claude-code"),
        (Harness.AGY, "gemini-3.8-flash-low", "antigravity"),
    ],
)
@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        (None, "missing root session record"),
        ({"run": sha256_64("another run")}, "missing run hash in session records"),
        ({"root": sha256_64("parent")}, "missing root session hash"),
        ({"harness": "{slug}"}, "missing {slug} harness version"),
        ({"harness": "{slug}:"}, "missing {slug} harness version"),
        ({"harness": "other:1.2.3"}, "missing {slug} harness version"),
    ],
)
def test_review_without_session_or_version_refuses_to_post(
    tmp_path: Path,
    mocker: MockerFixture,
    configuration: tuple[Harness, str, str],
    changes: dict[str, str] | None,
    reason: str,
) -> None:
    harness, model, slug = configuration
    commit = "a" * 40
    run = make_run(
        tmp_path,
        profile="review",
        reason="review",
        commit=commit,
        harness=harness.value,
        model=model,
        timeout=60,
        claude_profile="primary" if harness is Harness.CLAUDE else None,
    )
    worktree = runfiles.private_dir(run.home / "worktree")
    prepared = state.Prepared(
        RunPaths(
            str(run.home),
            str(worktree),
            str(run.tmpdir),
            str(runfiles.private_dir(run.tmpdir.parent / "codex")),
            str(run.tmpdir / "audit"),
        ),
        credentials.Delivery({}, None, claude_profile=None),
        None,
    )
    workspace = Path(prepared.paths.worktree)
    records = workspace / ".git" / "tbhbdev-state"
    sessions = records / "sessions"
    sessions.mkdir(parents=True)
    run_hash = sha256_64(run.files.name)
    root = sha256_64("session")
    if changes is not None:
        record = {
            "run": run_hash,
            "root": root,
            "harness": f"{slug}:1.2.3",
        }
        record.update({key: value.format(slug=slug) for key, value in changes.items()})
        (sessions / f"{hx(root)}.json").write_text(json.dumps(record))
    (records / "review-7.md").write_text(
        f"---\npr: 7\ncommit_id: '{commit}'\nevent: COMMENT\n---\n\n"
        "## Summary\n\nThe tests cover the change.\n\n"
        "## Verification\n\n- Read the diff.\n"
    )
    run.files.write("out.final", f"Review complete.\nVERDICT: GO {commit}\n")

    def unexpected_call(*_args: object, **_kwargs: object) -> None:
        pytest.fail("review posting tried to request a token or call GitHub")

    mocker.patch.object(
        credentials, "review_post_token", side_effect=unexpected_call, autospec=True
    )
    mocker.patch.object(httpx2, "request", side_effect=unexpected_call, autospec=True)
    expected = f"{reason.format(slug=slug)} for run {run.files.name} ({run_hash})"
    assert not review_post.posted(run, prepared)
    assert run.files.path("log").read_text() == f"review not posted: {expected}\n"
