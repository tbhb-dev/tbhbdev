"""Tests for install command."""

import hashlib
import io
import json
import shlex
import shutil
import sys
import tomllib
from itertools import chain
from typing import TYPE_CHECKING

import pytest

from tbhbdev.gh_app import shim as gh_shim
from tbhbdev.install import command, hooks
from tbhbdev.testing.builders.install_expectations import (
    FOREIGN_CONFIG,
    THEIRS,
    shim_path,
    trusted_in,
)
from tbhbdev.testing.builders.install_world import make_repo

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tbhbdev.testing.builders.install_world import World


def test_main_installs_the_ssh_shim_beside_gh(world: World) -> None:
    assert command.main([], "p") == 0
    assert sorted(p.name for p in gh_shim.bin_dir().iterdir()) == [
        "gh",
        "scp",
        "sftp",
        "ssh",
        "tbhbdev-next",
    ]
    del world


def test_main_fails_when_only_the_statusline_step_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def step(*_args: object, **_kwargs: object) -> int:
        return 0

    def statusline(_env: object, *, dry_run: object) -> int:
        assert dry_run is False
        return 1

    for name in (
        "install_git_hooks",
        "install_gh_shim",
        "install_next_shim",
        "install_config",
    ):
        monkeypatch.setattr(command, name, step)
    monkeypatch.setattr(command, "install_statusline", statusline)
    assert command.main([], "p") == 1


@pytest.mark.parametrize("launcher", ["entry", "live", "module"])
@pytest.mark.parametrize("harness", ["claude", "codex", "antigravity"])
def test_main_installs_the_git_hooks_and_every_harness(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    launcher: str,
    harness: str,
) -> None:
    cli = world.bin / "tbhbdev"
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o755)
    monkeypatch.setattr(sys, "argv", [str(cli), "install"])
    invocation = [str(cli)]
    if launcher == "live":
        live = world.home / ".local/bin/tbhbdev"
        live.parent.mkdir(parents=True)
        live.symlink_to(cli)
        invocation = [str(live)]
    elif launcher == "module":
        monkeypatch.setattr(sys, "argv", ["__main__.py", "install"])
        invocation = [sys.executable, "-I", "-m", "tbhbdev"]
    assert command.main([], "tbhbdev install") == 0
    out = capsys.readouterr().out
    path = harness_paths(world)[harness]
    assert f"wrote {path}\n" in out
    assert "guard memory" not in path.read_text()
    config = json.loads(path.read_text())
    registrations = config.values() if harness == "antigravity" else [config["hooks"]]
    events = chain.from_iterable(
        registration.values() for registration in registrations
    )
    groups = chain.from_iterable(events)
    handlers = chain.from_iterable(group.get("hooks", [group]) for group in groups)
    commands = [shlex.split(handler["command"], comments=True) for handler in handlers]
    assert commands
    assert all(argv[: len(invocation)] == invocation for argv in commands)
    assert (world.hooks / "commit-msg").is_file()


def harness_paths(world: World) -> dict[str, Path]:
    return {
        "claude": world.home / ".claude/settings.json",
        "codex": world.home / ".codex/hooks.json",
        "antigravity": world.home / ".gemini/config/hooks.json",
    }


def test_install_removes_existing_memory_guard_handlers(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    executable = world.bin / "tbhbdev-next"
    executable.touch()
    executable.chmod(0o755)
    paths = harness_paths(world)
    for harness, path in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        stale = hooks.handler(f"guard memory {harness}", 10, program=str(executable))
        payload = (
            {"tbhbdev-memory": {"PreToolUse": [hooks.group("run_command", stale)]}}
            if harness == "antigravity"
            else {"hooks": {"PreToolUse": [hooks.group("Bash", stale)]}}
        )
        path.write_text(json.dumps(payload))

    assert command.main(["--hooks-only"], "p") == 0
    assert "memory guard:" not in capsys.readouterr().out
    for path in paths.values():
        assert "guard memory" not in path.read_text()
        assert "guard-gh-pr" in path.read_text()
    assert "tbhbdev-memory" not in json.loads(paths["antigravity"].read_text())

    assert command.main([], "p") == 0
    assert "memory guard:" not in capsys.readouterr().out
    for path in paths.values():
        assert "guard memory" not in path.read_text()


def test_main_adds_a_missing_designs_root_without_rewriting_settings(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    designs = world.repo / "Designs"
    designs.mkdir()
    config = tmp_path / "xdg/tbhbdev/config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    old = "# local settings\n\n[designs]\n\n[agent]\nactive = true\n"
    config.write_text(old)
    assert command.main(["--dry-run"], "p") == 0
    assert "would set [designs] root" in capsys.readouterr().out
    assert config.read_text() == old
    assert command.main([], "p") == 0
    updated = config.read_text()
    assert updated.startswith("# local settings\n")
    assert tomllib.loads(updated) == {
        "designs": {"root": str(designs)},
        "agent": {"active": True},
    }

    override = updated.replace(str(designs), "/custom/designs")
    config.write_text(override)
    assert command.main([], "p") == 0
    assert config.read_text() == override


def test_main_reports_an_invalid_designs_table(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.repo / "Designs").mkdir()
    config = tmp_path / "xdg/tbhbdev/config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    old = 'designs = "elsewhere"\n'
    config.write_text(old)
    assert command.main([], "p") == 1
    assert "[designs] must be a table" in capsys.readouterr().err
    assert config.read_text() == old


def test_main_reports_an_unreadable_designs_config(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.repo / "Designs").mkdir()
    config = tmp_path / "xdg/tbhbdev/config.toml"
    config.mkdir(parents=True)
    assert command.main([], "p") == 1
    assert f"cannot set [designs] root in {config}: it cannot be read" in (
        capsys.readouterr().err
    )


def test_hooks_only_installs_harnesses_without_running_git(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make_repo(world.home / "Code/github.com/tbhb-dev/example")
    trace = world.home / "git.trace"
    monkeypatch.setenv("GIT_TRACE", str(trace))
    monkeypatch.chdir(world.home)
    assert command.main(["--hooks-only"], "tbhbdev install") == 0
    assert not trace.exists()
    assert (world.home / ".claude" / "settings.json").is_file()
    assert (world.home / ".codex" / "hooks.json").is_file()
    assert world.prek_calls() == []
    assert [path.name for path in gh_shim.bin_dir().iterdir()] == ["tbhbdev-next"]


def test_hooks_only_still_refreshes_hooks_when_the_go_release_is_missing(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    monkeypatch.chdir(world.home)
    install_next = mocker.patch.object(
        command, "install_next_shim", autospec=True, return_value=1
    )
    assert command.main(["--hooks-only"], "tbhbdev install") == 0
    install_next.assert_called_once_with(dry_run=False)
    assert (world.home / ".claude" / "settings.json").is_file()


def test_main_hook_installs_only_the_payloads_git_hooks(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    payload = io.StringIO(json.dumps({"cwd": str(world.repo)}))
    monkeypatch.setattr(sys, "stdin", payload)
    assert command.main(["--hook"], "tbhbdev install") == 0
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("prek installed pre-commit\nprek installed pre-push\n")
    assert err.endswith(f"git hooks in {world.hooks}\n")
    assert (world.hooks / "commit-msg").is_file()
    assert list(world.home.iterdir()) == []


def test_main_honors_the_harness_config_variables(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    assert command.main([], "p") == 0
    assert (tmp_path / "claude" / "settings.json").is_file()
    assert (tmp_path / "codex" / "hooks.json").is_file()
    assert not (world.home / ".claude").exists()
    assert not (world.home / ".codex").exists()


def test_main_dry_run_writes_nothing(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command.main(["--dry-run"], "p") == 0
    out = capsys.readouterr().out
    assert out.startswith("would install prek's")
    # Codex's config.toml has two edits, trust and the environment, which a
    # dry run prints as the one diff a real run writes.
    assert out.count("+++ ") == 4
    assert out.count(f"+++ {world.home / '.codex' / 'config.toml'}\n") == 1
    assert f"gh-shim: would write {gh_shim.bin_dir() / 'gh'}\n" in out
    assert f"next-binary: would write {gh_shim.bin_dir() / 'tbhbdev-next'}\n" in out
    assert list(world.home.iterdir()) == []
    assert not gh_shim.bin_dir().parent.exists()
    assert world.prek_calls() == []


def test_main_dry_run_prints_one_codex_config_diff(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    config = world.home / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text(FOREIGN_CONFIG)
    assert command.main(["--dry-run"], "p") == 0
    out = capsys.readouterr().out
    assert out.count(f"+++ {config}\n") == 1
    assert out.count('+SSH_AUTH_SOCK = ""\n') == 1
    assert '\n+[hooks.state."' in out
    assert config.read_text() == FOREIGN_CONFIG


def test_main_status_is_any_failure(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    path = world.home / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text("[]")
    assert command.main([], "p") == 1
    assert "claude: cannot merge" in capsys.readouterr().err
    assert (world.home / ".codex" / "hooks.json").is_file()


@pytest.mark.parametrize("failing", ["install_git_hooks", "install_gh_shim"])
def test_main_status_keeps_an_early_failure(
    world: World, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    def fail(*_args: object, **_kwargs: object) -> int:
        return 1

    monkeypatch.setattr(command, failing, fail)
    assert command.main([], "p") == 1
    assert (world.home / ".codex" / "hooks.json").is_file()


def test_main_goes_on_after_a_config_it_cannot_read(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.home / ".claude" / "settings.json").mkdir(parents=True)
    assert command.main([], "p") == 1
    assert "claude: cannot merge" in capsys.readouterr().err
    assert (world.home / ".codex" / "hooks.json").is_file()
    assert (world.home / ".gemini" / "config" / "hooks.json").is_file()


def test_main_twice_changes_nothing_the_second_time(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert shutil.which("op") is None
    assert command.main([], "p") == 0
    capsys.readouterr()
    before = {
        p: (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns)
        for root in (world.home, gh_shim.bin_dir())
        for p in root.rglob("*")
        if p.is_file()
    }
    assert command.main([], "p") == 0
    out = capsys.readouterr().out
    for path in (
        world.home / ".claude" / "settings.json",
        world.home / ".codex" / "hooks.json",
        world.home / ".gemini" / "config" / "hooks.json",
        shim_path(),
    ):
        assert f"{path} is up to date\n" in out
    assert "wrote" not in out
    after = {
        p: (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns)
        for root in (world.home, gh_shim.bin_dir())
        for p in root.rglob("*")
        if p.is_file()
    }
    assert after == before
    assert not [p for p in world.home.rglob("*") if "tbhbdev-backup" in p.name]
    settings = json.loads((world.home / ".claude" / "settings.json").read_text())
    assert settings["env"] == {"SSH_AUTH_SOCK": ""}
    assert "PATH" not in settings["env"]
    codex = tomllib.loads((world.home / ".codex" / "config.toml").read_text())
    assert (
        codex.pop("hooks")["state"].keys()
        == trusted_in(world.home / ".codex" / "config.toml").keys()
    )
    assert codex == {"shell_environment_policy": {"set": {"SSH_AUTH_SOCK": ""}}}


def test_main_keeps_existing_settings_and_codex_keys(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = world.home / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"env": {"FOO": "1"}, "model": "opus"}))
    config = world.home / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text(
        '# keep me\nmodel = "o3"\n\n[shell_environment_policy]\ninherit = "core"\n'
        '\n[shell_environment_policy.set]\nBAR = "2"\n'
    )
    assert command.main([], "p") == 0
    capsys.readouterr()
    merged = json.loads(settings.read_text())
    assert merged["env"] == {"FOO": "1", "SSH_AUTH_SOCK": ""}
    assert merged["model"] == "opus"
    text = config.read_text()
    assert text.startswith('# keep me\nmodel = "o3"\n')
    parsed = tomllib.loads(text)
    assert parsed.pop("hooks")["state"]
    assert parsed == {
        "model": "o3",
        "shell_environment_policy": {
            "inherit": "core",
            "set": {"BAR": "2", "SSH_AUTH_SOCK": ""},
        },
    }


def test_main_twice_with_existing_configs_changes_nothing_the_second_time(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = world.home / ".claude" / "settings.json"
    settings.parent.mkdir()
    existing = {"FOO": "1", "SSH_AUTH_SOCK": "/x"}
    user_stop = [{"hooks": [THEIRS]}]
    settings.write_text(json.dumps({"hooks": {"Stop": user_stop}, "env": existing}))
    config = world.home / ".codex" / "config.toml"
    config.parent.mkdir()
    codex_hooks = config.with_name("hooks.json")
    codex_hooks.write_text(json.dumps({"hooks": {"Stop": user_stop}}) + "\r\n")
    config.write_text(
        '# keep me\nmodel = "o3"\n\n[shell_environment_policy.set]\n'
        'SSH_AUTH_SOCK = "/x"\nBAR = "2"\n'
    )
    before = {path: path.read_bytes() for path in (settings, codex_hooks, config)}
    assert command.main(["--hooks-only"], "p") == 0
    assert command.main(["--dry-run"], "p") == 0
    preview = capsys.readouterr().out
    for path, old in before.items():
        assert f"+++ {path}\n" in preview
        assert path.read_bytes() == old
    assert command.main([], "p") == 0
    capsys.readouterr()
    snapshot = {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in [*world.home.rglob("*"), *gh_shim.bin_dir().rglob("*")]
        if p.is_file()
    }
    for path, harness in ((settings, "claude"), (codex_hooks, "codex")):
        stop = json.loads(path.read_text())["hooks"]["Stop"]
        assert stop == [
            *user_stop,
            *hooks.stop_hooks(harness, program=(sys.executable, "-I", "-m", "tbhbdev"))[
                "Stop"
            ],
        ]
    assert f"{codex_hooks}:stop:1:0" in trusted_in(config)
    assert json.loads(settings.read_text())["env"] == {"FOO": "1", "SSH_AUTH_SOCK": ""}
    assert 'SSH_AUTH_SOCK = ""' in config.read_text()
    assert command.main([], "p") == 0
    out = capsys.readouterr().out
    assert f"claude: {settings} is up to date\n" in out
    assert f"codex: 12 hooks already trusted in {config}\n" in out
    assert "wrote" not in out
    assert snapshot == {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in [*world.home.rglob("*"), *gh_shim.bin_dir().rglob("*")]
        if p.is_file()
    }
    backups = [p for p in world.home.rglob("*") if "tbhbdev-backup" in p.name]
    assert len(backups) == 3


USER_CODEX_CONFIG = """# my Codex settings
model = "o3"

[env]
MINE = "1"

[shell_environment_policy]
inherit = "core"

[shell_environment_policy.set]
BAR = "2"

[hooks.state."/elsewhere/hooks.json:pre_tool_use:0:0"]
trusted_hash = "sha256:foreign"
"""


def test_main_twice_trusts_every_codex_hook_and_sets_the_environment(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    config = world.home / ".codex" / "config.toml"
    hooks_path = world.home / ".codex" / "hooks.json"
    config.parent.mkdir()
    config.write_text(USER_CODEX_CONFIG)
    assert command.main([], "p") == 0
    capsys.readouterr()
    first = config.read_bytes()
    parsed = tomllib.loads(first.decode())
    # Each Codex trust entry hashes the command and matcher actually written.
    written = json.loads(hooks_path.read_text())["hooks"]
    ours = [
        (event, at, one)
        for event, groups in written.items()
        for at, group in enumerate(groups)
        for one in group["hooks"]
    ]
    assert len(ours) == 12
    expected = {"/elsewhere/hooks.json:pre_tool_use:0:0": "sha256:foreign"}
    for event, at, one in ours:
        assert one["timeout"] == hooks.CODEX_TIMEOUT
        label = {
            "SessionStart": "session_start",
            "SubagentStart": "subagent_start",
            "Stop": "stop",
        }
        label = label.get(event, "post_tool_use" if "Post" in event else "pre_tool_use")
        group = written[event][at]
        body = {
            "event_name": label,
            "hooks": [
                {
                    "type": "command",
                    "command": one["command"],
                    "timeout": 600,
                    "async": False,
                }
            ],
        }
        if "matcher" in group:
            body["matcher"] = group["matcher"]
        compact = json.dumps(body, separators=(",", ":"), sort_keys=True)
        expected[f"{hooks_path}:{label}:{at}:0"] = (
            "sha256:" + hashlib.sha256(compact.encode()).hexdigest()
        )
    assert trusted_in(config) == expected
    # The environment is set, and none of the user's keys is lost.
    assert parsed["shell_environment_policy"] == {
        "inherit": "core",
        "set": {"BAR": "2", "SSH_AUTH_SOCK": ""},
    }
    assert parsed["env"] == {"MINE": "1"}
    assert parsed["model"] == "o3"
    assert first.decode().startswith('# my Codex settings\nmodel = "o3"\n')
    # A second run writes nothing.
    snapshot = {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in world.home.rglob("*")
        if p.is_file()
    }
    assert command.main([], "p") == 0
    out = capsys.readouterr().out
    assert f"codex: 12 hooks already trusted in {config}\n" in out
    assert "wrote" not in out
    assert config.read_bytes() == first
    assert snapshot == {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in world.home.rglob("*")
        if p.is_file()
    }


@pytest.mark.parametrize("argv", [[], ["--hooks-only"], ["--dry-run"]])
@pytest.mark.parametrize("explicit_xdg", [False, True])
def test_main_preserves_home_mise_files(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    *,
    explicit_xdg: bool,
) -> None:
    if explicit_xdg:
        xdg_config = world.home.parent / "explicit-xdg"
        monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_config))
        mise_dir = xdg_config / "mise"
    else:
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        mise_dir = world.home / ".config" / "mise"
    mise_dir.mkdir(parents=True)
    config = mise_dir / "config.toml"
    lock = mise_dir / "mise.lock"
    config_bytes = b'[tools]\ncue = "0.18.0"\n'
    lock_bytes = b'[tools.cue]\nversion = "0.18.0"\n'
    config.write_bytes(config_bytes)
    lock.write_bytes(lock_bytes)

    assert command.main(argv, "tbhbdev install") == 0
    out = capsys.readouterr().out
    assert config.read_bytes() == config_bytes
    assert lock.read_bytes() == lock_bytes
    if argv == ["--dry-run"]:
        assert "would remove" not in out
        assert str(config) not in out
        assert str(lock) not in out


def test_main_supervise_passes_the_loop_and_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[str], float]] = []

    def run(argv: list[str], interval: float) -> int:
        calls.append((argv, interval))
        return 7

    monkeypatch.setattr(command.supervise, "run", run)
    argv = ["supervise", "--interval", "5", "--", "loop", "--once"]
    assert command.main(argv, "p") == 7
    assert calls == [(["loop", "--once"], 5.0)]
