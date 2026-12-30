"""Build harness commands from literal run inputs."""

import dataclasses
import itertools
import json
import tomllib

import pytest

from tbhbdev.agent.decisions import request
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.agent.run_host import command_line, environment
from tbhbdev.testing.builders.agent import LINUX, paths, settings
from tbhbdev.testing.builders.run_request import BUILD, CLAUDE


@pytest.mark.parametrize("harness", Harness)
@pytest.mark.parametrize("profile", [p for p in Profile if p is not Profile.SCRATCH])
def test_full_access_arguments(harness: Harness, profile: Profile) -> None:
    value = request.parse(
        BUILD
        | {
            "harness": harness.value,
            "profile": profile.value,
            "commit": "a" * 40 if profile is not Profile.BUILD else None,
            "claude_profile": "primary" if harness is Harness.CLAUDE else None,
            "reason": "review" if harness is Harness.CLAUDE else None,
            "timeout": 900 if harness is Harness.AGY else None,
            "unsandboxed": True,
            "size_exempt": "api/**:docs/**" if profile is Profile.BUILD else None,
        }
    )
    files = paths("agent")
    files = dataclasses.replace(
        files, worktree="/example/repo.with.dots", signing_socket="/example/sign.sock"
    )
    policy = environment.build(settings(), LINUX, value, files, "/example/bin")
    trace = f"{files.tmpdir}/git.trace" if profile is Profile.BUILD else None
    if trace is not None:
        policy.env["GIT_TRACE2_EVENT"] = trace
    command = command_line.harness(
        value,
        policy,
        worktree=files.worktree,
        executable="/example/tool",
        final_message="/example/final",
        stop_hooks={"Stop": []},
        agy_project="/example/project",
        agy_brief="--literal brief",
        schema_file="/example/schema",
        schema_text='{"type":"object"}',
    )
    assert command[0] == "/example/tool"
    if harness is Harness.CODEX:
        assert command[1] == "exec"
        assert command[command.index("-s") + 1] == "danger-full-access"
        assert "--ephemeral" not in command
        assert "--json" not in command
        assert "--disable" not in command
        assert command[-5:] == (
            "--output-schema",
            "/example/schema",
            "--output-last-message",
            "/example/final",
            "-",
        )
        overrides = "\n".join(
            item for flag, item in itertools.pairwise(command) if flag == "-c"
        )
        config = tomllib.loads(overrides)
        assert config["projects"] == {files.worktree: {"trust_level": "untrusted"}}
        assert config["features"]["network_proxy"] == {"enabled": False}
        assert config["sandbox_workspace_write"] == {"network_access": True}
        assert (
            config["agents"]["default_subagent_model"]
            == settings().codex.subagent_model
        )
        assert config["shell_environment_policy"]["exclude"] == ["GIT_*"]
        # Bazel's Go fetch rule rejects a count of 0, so no count is set at all.
        shell_env = config["shell_environment_policy"]["set"]
        assert shell_env.get("GIT_TRACE2_EVENT") == trace
        assert shell_env.get("PR_SIZE_EXEMPT") == value.size_exempt
        assert "GIT_CONFIG_COUNT" not in shell_env
        assert (
            config["shell_environment_policy"]["set"]["SSH_AUTH_SOCK"]
            == files.signing_socket
        )
    elif harness is Harness.CLAUDE:
        assert command[1] == "-p"
        assert command[command.index("--permission-mode") + 1] == "bypassPermissions"
        assert command[command.index("--setting-sources") + 1] == ""
        assert "--tools" not in command
        assert "--disable-slash-commands" not in command
        config = json.loads(command[command.index("--settings") + 1])
        assert config["sandbox"] == {"enabled": False}
        assert config["env"]["CLAUDE_CODE_FORK_SUBAGENT"] == "0"
        assert set(config["hooks"]) == {
            "PostToolUse",
            "PostToolUseFailure",
            "PreToolUse",
            "Stop",
        }
        assert command[-4:] == (
            "--output-format",
            "json",
            "--json-schema",
            '{"type":"object"}',
        )
    else:
        assert "--dangerously-skip-permissions" in command
        assert "--mode" not in command
        assert command[-4:-1] == ("--print-timeout", "900s", "--print")
        assert command[-1].endswith("\n--literal brief")


def test_agy_build_text_names_the_worktree_and_forbids_background_waits() -> None:
    value = request.parse(BUILD | {"harness": "agy", "timeout": 60})
    files = paths("agent")
    policy = environment.build(settings(), LINUX, value, files, "/example/bin")
    command = command_line.harness(
        value,
        policy,
        worktree=files.worktree,
        executable="/example/tool",
        final_message="/example/final",
        stop_hooks={},
        agy_project="/example/project",
        agy_brief="the brief",
    )
    assert command[command.index("--output-format") + 1] == "stream-json"
    text = command[command.index("--print") + 1]
    assert text.startswith(
        f"Run shell commands in {files.worktree} unless the task names another"
        " directory."
    )
    assert text.endswith("\n\nthe brief")
    for sentence in (
        "Run every command in the foreground under `timeout`.",
        "Never start a command in the background and wait for it.",
        "When your work is pushed, end your turn.",
    ):
        assert sentence in text


def test_agy_project_uses_the_supplied_run_facts() -> None:
    assert json.loads(command_line.agy_project("sample", "/repo", 600)) == {
        "name": "agent-sample",
        "path": "/repo",
        "permissions": [],
        "timeout": 600,
    }


@pytest.mark.parametrize(
    ("project", "brief", "timeout", "error"),
    [
        (None, "example", 60, "requires agy_project"),
        ("/example/project", None, 60, "requires agy_brief"),
        ("/example/project", "example", None, "requires a timeout"),
    ],
)
def test_agy_command_refuses_missing_inputs(
    project: str | None, brief: str | None, timeout: int | None, error: str
) -> None:
    value = request.parse(BUILD | {"harness": "agy", "timeout": 60})
    files = paths("agent")
    policy = environment.build(settings(), LINUX, value, files, "/example/bin")
    with pytest.raises(Invalid, match=error):
        command_line.harness(
            dataclasses.replace(value, timeout=timeout),
            policy,
            worktree=files.worktree,
            executable="/example/tool",
            final_message="/example/final",
            stop_hooks={},
            agy_project=project,
            agy_brief=brief,
        )


@pytest.mark.parametrize(
    ("profile", "harness"),
    [(Profile.REVIEW, Harness.CODEX), (Profile.BUILD, Harness.CLAUDE)],
)
def test_command_refuses_unmatched_policy(
    profile: Profile,
    harness: Harness,
) -> None:
    value = request.parse(BUILD)
    files = paths("agent")
    policy = environment.build(settings(), LINUX, value, files, "/example/bin")
    with pytest.raises(
        Invalid, match="policy was built for another harness or profile"
    ):
        command_line.harness(
            value,
            dataclasses.replace(policy, profile=profile, harness=harness),
            worktree=files.worktree,
            executable="/example/tool",
            final_message="/example/final",
            stop_hooks={},
        )


def test_claude_plan_mode_passes_plan_permission_and_plans_directory() -> None:
    value = request.parse(CLAUDE | {"unsandboxed": True})
    files = dataclasses.replace(paths("agent"), plans_dir="/example/plans")
    policy = environment.build(settings(), LINUX, value, files, "/example/bin")
    command = command_line.harness(
        value,
        policy,
        worktree=files.worktree,
        executable="/example/tool",
        final_message="/example/final",
        stop_hooks={"Stop": []},
        permission_mode="plan",
    )
    assert command[command.index("--permission-mode") + 1] == "plan"
    config = json.loads(command[command.index("--settings") + 1])
    assert config["plansDirectory"] == "/example/plans"


def test_claude_json_output_without_schema() -> None:
    value = request.parse(CLAUDE | {"unsandboxed": True})
    files = paths("agent")
    policy = environment.build(settings(), LINUX, value, files, "/example/bin")
    command = command_line.harness(
        value,
        policy,
        worktree=files.worktree,
        executable="/example/tool",
        final_message="/example/final",
        stop_hooks={"Stop": []},
        json_output=True,
    )
    assert command[-2:] == ("--output-format", "json")
    assert "--json-schema" not in command


@pytest.mark.parametrize("harness", [Harness.CLAUDE, Harness.CODEX])
def test_tool_free_arguments(harness: Harness) -> None:
    base = CLAUDE if harness is Harness.CLAUDE else BUILD
    value = request.parse(base | {"profile": "scratch", "repo": "", "no_tools": True})
    files = paths("agent")
    policy = environment.build(settings(), LINUX, value, files, "/example/bin")
    command = command_line.harness(
        value,
        policy,
        worktree=files.worktree,
        executable="/example/tool",
        final_message="/example/final",
        stop_hooks={},
    )
    if harness is Harness.CLAUDE:
        assert command[-3:] == ("--tools", "", "--disable-slash-commands")
        return
    assert command[command.index("-s") + 1] == "read-only"
    assert "--json" in command
    assert command[-3:] == ("--output-last-message", "/example/final", "-")
    config = tomllib.loads(
        "\n".join(item for flag, item in itertools.pairwise(command) if flag == "-c")
    )
    assert config["agents"] == {"enabled": False}
    assert config["web_search"] == "disabled"
    assert "sandbox_workspace_write" not in config
    assert " ".join(
        item for flag, item in itertools.pairwise(command) if flag == "--disable"
    ) == (
        "shell_tool unified_exec code_mode_host view_image image_generation "
        "apps plugins browser_use computer_use multi_agent sleep_tool"
    )
