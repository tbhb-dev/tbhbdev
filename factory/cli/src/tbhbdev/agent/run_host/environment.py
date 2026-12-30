"""Build a full-access harness environment and settings from run values."""

import shlex
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from tbhbdev.agent.bundle import home as bundle_home
from tbhbdev.agent.bundle import stamp as bundle_stamp
from tbhbdev.agent.model import (
    OS,
    AgyPolicy,
    ClaudePolicy,
    CodexPolicy,
    Harness,
    Host,
    Invalid,
    Policy,
    Profile,
    RunPaths,
    RunRequest,
    Settings,
)

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON

LINUX_LANG = "C.UTF-8"
MACOS_LANG = "en_US.UTF-8"
XDIST_WORKERS = "4"
SWITCH_ON = "1"
GH_CONFIG_SUBDIR = "gh"
DOCKER_CONFIG_SUBDIR = "docker"
STAMP_DIR_SUBDIR = "hook-builds"
_CLAUDE_SUBAGENT_ENV = {"CLAUDE_CODE_FORK_SUBAGENT": "0"}


def resolve(home: str, path: str) -> str:
    """PATH as an absolute path, resolved against HOME unless it's absolute."""
    return str(PurePosixPath(home) / path)


def tool_path(settings: Settings, host: Host, home: str) -> str:
    search = settings.sandbox.path
    entries = search.linux if host.os is OS.LINUX else search.macos
    return ":".join(resolve(home, e) for e in entries)


def _check(host: Host, *, account: str) -> None:
    if account not in host.accounts:
        message = f"policy account {account!r} isn't one of the accounts of {host.name}"
        raise Invalid(message)


def _hooks(program: str) -> JSON:
    """The settings' hooks: the Agent model guard and the shell-call recorder.

    A launch may name any model. Hooks stay on for this, so the user's own
    hooks load too. `onFailure: "block"` makes a guard that cannot run (a
    missing binary, a timeout, a crash) refuse the launch instead of
    letting it through. The recorder has no such flag: a failed record never
    stops a shell call. It runs after a call that exits zero and after one
    that fails, so every shell call leaves a line.
    """
    guard = {
        "type": "command",
        "command": f"{program} guard-agent-model",
        "onFailure": "block",
    }
    record = {
        "matcher": "Bash",
        "hooks": [{"type": "command", "command": f"{program} tool-call"}],
    }
    return {
        "PreToolUse": [{"matcher": "Agent", "hooks": [guard]}],
        "PostToolUse": [record],
        "PostToolUseFailure": [record],
    }


def program(host: Host, home: str) -> str:
    """Choose the binary for the Claude hooks, quoted for the shell."""
    program = bundle_home.program()
    if program == "tbhbdev":
        program = host.tbhbdev or resolve(home, ".local/bin/tbhbdev")
    return shlex.quote(program)


def environment(
    host: Host, harness: Harness, paths: RunPaths, account: str, tool_search: str
) -> dict[str, str]:
    """The child's whole environment: an allowlist, with no parent values.

    The two config-directory variables name directories under the private
    TMPDIR that run-host creates and fills. They hold no credential.
    """
    env = {
        "PATH": tool_search,
        "HOME": paths.home,
        "USER": account,
        "LOGNAME": account,
        "SHELL": f"/bin/{host.shell}",
        "LANG": LINUX_LANG if host.os is OS.LINUX else MACOS_LANG,
        "TMPDIR": paths.tmpdir,
        "CLAUDE_CODE_TMPDIR": paths.tmpdir,
        "TMPPREFIX": resolve(paths.tmpdir, "zsh"),
        "DOCKER_CONFIG": resolve(paths.tmpdir, DOCKER_CONFIG_SUBDIR),
        "GH_CONFIG_DIR": resolve(paths.tmpdir, GH_CONFIG_SUBDIR),
        "PYTEST_DEBUG_TEMPROOT": paths.tmpdir,
        "PYTEST_XDIST_AUTO_NUM_WORKERS": XDIST_WORKERS,
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_COUNT": "7",
    }
    overrides = (
        ("core.fsmonitor", "false"),
        ("safe.bareRepository", "explicit"),
        ("diff.ignoreSubmodules", "all"),
        ("status.submoduleSummary", "false"),
        ("protocol.ext.allow", "never"),
        # `user` lets the run's own `git fetch` read its mirror but refuses the
        # file transport for a submodule or any other git-started fetch.
        ("protocol.file.allow", "user"),
        ("diff.external", ""),
    )
    for index, (key, value) in enumerate(overrides):
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    if harness is Harness.CODEX:
        env["CODEX_HOME"] = paths.codex_home
    if harness is Harness.AGY:
        # Without it, agy picks the macOS keychain, which the agent account lacks.
        env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = SWITCH_ON
    if paths.signing_socket is not None:
        env["SSH_AUTH_SOCK"] = paths.signing_socket
    if paths.run_log is not None:
        env[bundle_stamp.LOG_ENV] = paths.run_log
        env[bundle_stamp.DIR_ENV] = resolve(paths.tmpdir, STAMP_DIR_SUBDIR)
    return env


def _claude(
    env: dict[str, str], program: str, *, plans_dir: str | None = None
) -> ClaudePolicy:
    # Claude user settings override the process environment.
    extra = {"plansDirectory": plans_dir} if plans_dir is not None else {}
    return ClaudePolicy(
        {
            "env": {
                "CLAUDE_CODE_TMPDIR": env["CLAUDE_CODE_TMPDIR"],
                "GH_CONFIG_DIR": env["GH_CONFIG_DIR"],
                "DOCKER_CONFIG": env["DOCKER_CONFIG"],
                **_CLAUDE_SUBAGENT_ENV,
            },
            "hooks": _hooks(program),
            "sandbox": {"enabled": False},
            **extra,
        }
    )


def build(
    settings: Settings,
    host: Host,
    request: RunRequest,
    paths: RunPaths,
    tool_search: str,
) -> Policy:
    _check(host, account=request.account)
    harness = request.harness
    profile = request.profile
    env = environment(host, harness, paths, request.account, tool_search)
    if request.size_exempt is not None:
        env["PR_SIZE_EXEMPT"] = request.size_exempt
    detail: CodexPolicy | ClaudePolicy | AgyPolicy
    if harness is Harness.CODEX:
        codex = settings.codex
        search = (
            codex.web_search_build
            if profile is Profile.BUILD
            else codex.web_search_review
        )
        detail = CodexPolicy("never", search, codex.subagent_model)
    elif harness is Harness.CLAUDE:
        detail = _claude(env, program(host, paths.home), plans_dir=paths.plans_dir)
    else:
        detail = AgyPolicy()
    return Policy(harness, profile, env, detail, tool_search)


def hook_environment(value: Policy) -> dict[str, str]:
    """Reflect the shell overrides each harness applies to its launch environment."""
    if value.harness is Harness.CODEX:
        shell = {
            key: val for key, val in value.env.items() if not key.startswith("GIT_")
        }
        return shell | {"PATH": value.tool_path}
    return value.env
