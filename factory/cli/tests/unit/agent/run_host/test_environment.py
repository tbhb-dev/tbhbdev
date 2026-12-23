"""Construct harness settings and hook variables without reading the host."""

import dataclasses
from typing import TYPE_CHECKING
lazy from pathlib import Path

import pytest

from tbhbdev.agent.bundle import home, stamp
from tbhbdev.agent.decisions import request
from tbhbdev.agent.model import (
    ClaudePolicy,
    CodexPolicy,
    Harness,
    Host,
    Invalid,
    Profile,
    WebSearch,
)
from tbhbdev.agent.run_host import environment
from tbhbdev.testing.builders.agent import LINUX, MACOS, paths, settings
from tbhbdev.testing.builders.run_request import BUILD, CLAUDE

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.mark.parametrize(("host", "lang"), [(LINUX, "C.UTF-8"), (MACOS, "en_US.UTF-8")])
def test_codex_environment_and_hook_overrides(host: Host, lang: str) -> None:
    value = request.parse(BUILD | {"unsandboxed": True})
    files = dataclasses.replace(paths("agent"), signing_socket="/example/sign.sock")
    config = settings()
    config = dataclasses.replace(
        config,
        codex=dataclasses.replace(config.codex, web_search_build=WebSearch.CACHED),
    )
    policy = environment.build(config, host, value, files, "/example/bin")
    assert policy.profile is Profile.BUILD
    assert isinstance(policy.detail, CodexPolicy)
    assert policy.detail.web_search is WebSearch.CACHED
    assert policy.env["HOME"] == files.home
    assert policy.env["PATH"] == "/example/bin"
    assert policy.env["LANG"] == lang
    assert policy.env["CODEX_HOME"] == files.codex_home
    assert policy.env["GH_CONFIG_DIR"] == f"{files.tmpdir}/gh"
    assert policy.env["SSH_AUTH_SOCK"] == files.signing_socket
    assert policy.env["GIT_CONFIG_COUNT"] == "7"
    hooks = environment.hook_environment(policy)
    assert hooks["PATH"] == "/example/bin"
    assert not [key for key in hooks if key.startswith("GIT_")]


@pytest.mark.parametrize("shipped", [False, True])
def test_claude_hooks_use_the_supplied_command(
    tmp_path: Path, mocker: MockerFixture, *, shipped: bool
) -> None:
    program = str(tmp_path / "tools with spaces/tbhbdev")
    host = dataclasses.replace(LINUX, tbhbdev=program)
    if shipped:
        bundle = tmp_path / "state with spaces/agent-runs/n.cli"
        mocker.patch.object(
            home,
            "module_file",
            autospec=True,
            return_value=str(bundle / "lib/tbhbdev/__init__.py"),
        )
        program = f"{bundle}/bin/tbhbdev"
    value = request.parse(
        BUILD
        | {
            "harness": Harness.CLAUDE.value,
            "claude_profile": "primary",
            "reason": "task",
            "unsandboxed": True,
        }
    )
    policy = environment.build(settings(), host, value, paths("agent"), "/example/bin")
    assert isinstance(policy.detail, ClaudePolicy)
    assert environment.hook_environment(policy) == policy.env
    record = {
        "matcher": "Bash",
        "hooks": [{"type": "command", "command": f"'{program}' tool-call"}],
    }
    assert policy.detail.settings["hooks"] == {
        "PreToolUse": [
            {
                "matcher": "Agent",
                "hooks": [
                    {
                        "type": "command",
                        "command": f"'{program}' guard-agent-model",
                        "onFailure": "block",
                    }
                ],
            }
        ],
        "PostToolUse": [record],
        "PostToolUseFailure": [record],
    }


def test_policy_refuses_an_account_the_host_does_not_enable() -> None:
    value = request.parse(BUILD | {"account": "other"})
    with pytest.raises(Invalid, match="isn't one of the accounts"):
        environment.build(settings(), LINUX, value, paths("other"), "/example/bin")


@pytest.mark.parametrize("harness", Harness)
def test_stamp_variables_are_set_only_when_run_log_is_present(harness: Harness) -> None:
    value = request.parse(
        BUILD
        | {
            "harness": harness.value,
            "claude_profile": "primary" if harness is Harness.CLAUDE else None,
            "reason": "task" if harness is Harness.CLAUDE else None,
            "timeout": 900 if harness is Harness.AGY else None,
            "unsandboxed": True,
        }
    )
    run_log = "/example/state/tbhbdev/agent-runs/run1.log"
    files = dataclasses.replace(paths("agent"), run_log=run_log)
    policy = environment.build(settings(), LINUX, value, files, "/example/bin")
    expected_dir = f"{files.tmpdir}/{environment.STAMP_DIR_SUBDIR}"
    assert policy.env[stamp.LOG_ENV] == run_log
    assert policy.env[stamp.DIR_ENV] == expected_dir
    hooks = environment.hook_environment(policy)
    assert hooks[stamp.LOG_ENV] == run_log
    assert hooks[stamp.DIR_ENV] == expected_dir

    without_log = environment.build(
        settings(), LINUX, value, paths("agent"), "/example/bin"
    )
    assert stamp.LOG_ENV not in without_log.env
    assert stamp.DIR_ENV not in without_log.env


@pytest.mark.parametrize("harness", Harness)
def test_only_agy_is_forced_to_its_sign_in_file(harness: Harness) -> None:
    env = environment.environment(
        MACOS, harness, paths("agent"), "agent", "/example/bin"
    )
    expected = "1" if harness is Harness.AGY else None
    assert env.get("AGY_CLI_FORCE_FILE_TOKEN_STORAGE") == expected


def test_claude_settings_include_plans_directory_only_when_set() -> None:
    value = request.parse(CLAUDE | {"unsandboxed": True})
    base = paths("agent")
    without = environment.build(settings(), LINUX, value, base, "/example/bin")
    assert isinstance(without.detail, ClaudePolicy)
    assert "plansDirectory" not in without.detail.settings
    with_plans = environment.build(
        settings(),
        LINUX,
        value,
        dataclasses.replace(base, plans_dir="/example/plans"),
        "/example/bin",
    )
    assert isinstance(with_plans.detail, ClaudePolicy)
    assert with_plans.detail.settings["plansDirectory"] == "/example/plans"
