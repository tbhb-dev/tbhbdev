"""Tests for install command."""

import hashlib
import io
import json
import shutil
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from unit.install.conftest import make_repo
from unit.install.expectations import (
    FOREIGN_CONFIG,
    THEIRS,
    marked,
    our_trust,
    shim_path,
    trust_hash,
    trusted_in,
)

from tbhbdev.gh_app import shim as gh_shim
from tbhbdev.install import command, hooks

if TYPE_CHECKING:
    from os import stat_result

    from unit.install.conftest import World


def test_main_installs_the_ssh_shim_beside_gh(world: World) -> None:
    assert command.main([], "p") == 0
    assert sorted(p.name for p in gh_shim.bin_dir().iterdir()) == ["gh", "ssh"]
    del world


def test_main_migrates_alpha_user_state(world: World) -> None:
    old = world.home.parent / "xdg-state/tbhbdev/tbhb-alpha"
    new = old.with_name("tbhbdev-state")
    old.mkdir(mode=0o700, parents=True)
    (old / "identity.json").write_text("{}")

    assert command.main(["--dry-run"], "p") == 0
    assert not new.exists()
    assert command.main([], "p") == 0
    assert old not in old.parent.iterdir()
    assert (new / "identity.json").read_text() == "{}"
    assert new.stat().st_mode & 0o777 == 0o700


def test_hooks_only_merges_alpha_user_state(world: World) -> None:
    old = world.home.parent / "xdg-state/tbhbdev/tbhb-alpha"
    new = old.with_name("tbhbdev-state")
    session = "0123456789abcdef.json"
    records = {
        session: ('{"model":"old","started_at":"first"}', '{"model":"current"}'),
        "launch.json": ('{"session":"old"}', '{"session":"current"}'),
        "events.log": ("old line", "current line\n"),
        "empty.log": ("", "current line\n"),
        "identical.log": ("same line\n", "same line\n"),
        "merge-writes.jsonl": ('{"old":1}\n', '{"current":1}\n'),
        "fedcba9876543210.json": ('{"model":"old"}', '{"model":"current"}'),
    }
    old.mkdir(parents=True)
    new.mkdir()
    for name, (legacy, current) in records.items():
        (old / name).write_text(legacy)
        (new / name).write_text(current)
    (old / "opened").mkdir()
    (old / "opened" / session).write_text('{"prs":[1]}')
    (new / "launch.json.legacy").write_text("previous archive")
    (new / "current-only").write_text("untouched")
    (old / "link").symlink_to("old-target")
    (new / "link").symlink_to("current-target")

    assert command.main(["--dry-run"], "p") == 0
    assert old.is_dir()
    for name, (_, current) in records.items():
        assert (new / name).read_text() == current

    assert command.main(["--hooks-only"], "p") == 0
    assert not old.exists()
    assert json.loads((new / session).read_text()) == {
        "model": "current",
        "started_at": "first",
    }
    assert (new / "launch.json").read_text() == records["launch.json"][1]
    assert (new / "events.log").read_text() == "old line\ncurrent line\n"
    assert (new / "merge-writes.jsonl").read_text() == '{"old":1}\n{"current":1}\n'
    for name in ("empty.log", "identical.log", "fedcba9876543210.json"):
        assert (new / name).read_text() == records[name][1]
    for name, (legacy, _) in records.items():
        suffix = ".legacy.1" if name == "launch.json" else ".legacy"
        assert (new / f"{name}{suffix}").read_text() == legacy
    assert (new / "launch.json.legacy").read_text() == "previous archive"
    assert (new / "opened" / session).read_text() == '{"prs":[1]}'
    assert (new / "current-only").read_text() == "untouched"
    assert (new / "link").readlink() == Path("current-target")
    assert (new / "link.legacy").readlink() == Path("old-target")


def test_hooks_only_keeps_alpha_state_when_a_copy_fails_verification(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    old = world.home.parent / "xdg-state/tbhbdev/tbhb-alpha"
    new = old.with_name("tbhbdev-state")
    old.mkdir(parents=True)
    new.mkdir()
    (old / "review-1.md").write_text("old draft")
    (new / "review-1.md").write_text("current draft")
    (old / "events.log").write_text("old line\n")
    (new / "events.log").write_text("current line\n")
    (old / "session-record.json").write_text("old record")
    copy2 = shutil.copy2

    def corrupt(
        source: Path, destination: Path, *, follow_symlinks: bool = True
    ) -> Path | str:
        copied = copy2(source, destination, follow_symlinks=follow_symlinks)
        if source.name == "session-record.json":
            destination.write_text("corrupt")
        return copied

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copy2", corrupt)
        assert command.main(["--hooks-only"], "p") == 1

    assert "cannot verify" in capsys.readouterr().err
    assert (old / "review-1.md").read_text() == "old draft"
    assert (old / "session-record.json").read_text() == "old record"
    assert (new / "review-1.md").read_text() == "current draft"
    assert not (new / "session-record.json").exists()

    assert command.main(["--hooks-only"], "p") == 0
    assert not old.exists()
    assert (new / "review-1.md.legacy").read_text() == "old draft"
    assert not (new / "review-1.md.legacy.1").exists()
    assert (new / "events.log").read_text() == "old line\ncurrent line\n"
    assert (new / "session-record.json").read_text() == "old record"


@pytest.mark.parametrize("exists_at_first_read", [False, True])
def test_migration_when_legacy_state_becomes_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    exists_at_first_read: bool,
) -> None:
    old = tmp_path / "tbhb-alpha"
    old.mkdir()
    lstat = Path.lstat

    def read_state(path: Path) -> stat_result:
        if path == old:
            if not exists_at_first_read:
                raise PermissionError(path)
            info = lstat(path)
            path.rmdir()
            return info
        return lstat(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", read_state)
        assert command.migrate_state(tmp_path, dry_run=False) == (
            0 if exists_at_first_read else 1
        )

    assert not (tmp_path / "tbhbdev-state").exists()
    assert old.exists() != exists_at_first_read
    if not exists_at_first_read:
        assert "cannot read state" in capsys.readouterr().err


def test_migration_keeps_legacy_state_when_an_entry_appears_during_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    old = tmp_path / "tbhb-alpha"
    new = tmp_path / "tbhbdev-state"
    old.mkdir()
    new.mkdir()
    (old / "identity.json").write_text("{}")
    copy2 = shutil.copy2

    def copy_with_new_entry(
        source: Path, target: Path, *, follow_symlinks: bool = True
    ) -> Path | str:
        copied = copy2(source, target, follow_symlinks=follow_symlinks)
        (old / "late.json").write_text("{}")
        return copied

    monkeypatch.setattr(shutil, "copy2", copy_with_new_entry)
    assert command.migrate_state(tmp_path, dry_run=False) == 1
    assert "cannot verify state added" in capsys.readouterr().err
    assert sorted(path.name for path in old.iterdir()) == ["identity.json", "late.json"]


@pytest.mark.parametrize("change_during_write", [True, False])
def test_migration_keeps_legacy_state_when_a_merged_log_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    change_during_write: bool,
) -> None:
    old = tmp_path / "tbhb-alpha"
    new = tmp_path / "tbhbdev-state"
    old.mkdir()
    new.mkdir()
    legacy_log = old / "events.log"
    current_log = new / "events.log"
    legacy_log.write_text("old line\n")
    current_log.write_text("current line\n")
    copymode = shutil.copymode
    replace = Path.replace

    def write_during_mode_copy(source: Path, target: Path) -> None:
        copymode(source, target)
        current_log.write_text("new line\n")

    def write_after_replace(source: Path, target: Path) -> Path:
        result = replace(source, target)
        target.write_text("new line\n")
        return result

    if change_during_write:
        monkeypatch.setattr(shutil, "copymode", write_during_mode_copy)
        diagnostic = "changed while merging state"
    else:
        monkeypatch.setattr(Path, "replace", write_after_replace)
        diagnostic = "cannot verify merged state"

    assert command.migrate_state(tmp_path, dry_run=False) == 1
    assert diagnostic in capsys.readouterr().err
    assert legacy_log.read_text() == "old line\n"
    assert current_log.read_text() == "new line\n"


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
        "install_config",
    ):
        monkeypatch.setattr(command, name, step)
    monkeypatch.setattr(command, "install_statusline", statusline)
    assert command.main([], "p") == 1


def test_main_installs_the_git_hooks_and_every_harness(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command.main([], "tbhbdev install") == 0
    out = capsys.readouterr().out
    for path in (
        world.home / ".claude" / "settings.json",
        world.home / ".codex" / "hooks.json",
        world.home / ".gemini" / "config" / "hooks.json",
    ):
        assert f"wrote {path}\n" in out
        assert path.is_file()
    assert (world.hooks / "commit-msg").is_file()


def test_hooks_only_installs_harnesses_and_migrates_git_hooks(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clone = make_repo(world.home / "Code/github.com/tbhb-dev/example")
    managed = clone / ".git" / "hooks"
    legacy = "# tbhbdev alpha agent identity hook (tbhbdev alpha install)\n"
    shims = [managed / name for name in ("commit-msg", "pre-push")]
    for path in shims:
        path.write_text(legacy)
    old = managed.parent / "tbhb-alpha" / "sessions"
    new = managed.parent / "tbhbdev-state" / "sessions"
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    session = "0123456789abcdef.json"
    (old / session).write_text('{"started_at":"first"}')
    (new / session).write_text('{"model":"current"}')
    monkeypatch.chdir(world.home)
    assert command.main(["--hooks-only"], "tbhbdev install") == 0
    for path in shims:
        assert "# tbhbdev agent identity hook (tbhbdev install)" in path.read_text()
    assert not old.parent.exists()
    assert json.loads((new / session).read_text()) == {
        "started_at": "first",
        "model": "current",
    }
    assert (new / f"{session}.legacy").read_text() == '{"started_at":"first"}'
    assert (world.home / ".claude" / "settings.json").is_file()
    assert (world.home / ".codex" / "hooks.json").is_file()
    assert world.prek_calls() == []
    assert not gh_shim.bin_dir().exists()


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
        assert stop == [*user_stop, *hooks.stop_hooks(harness)["Stop"]]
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
    # Every Codex handler of ours has the hash of what is on disk, including the
    # gh poll guard, whose hash is spelled out here rather than computed.
    written = json.loads(hooks_path.read_text())["hooks"]
    ours = [
        (event, at, one)
        for event, groups in written.items()
        for at, group in enumerate(groups)
        for one in group["hooks"]
    ]
    assert len(ours) == 12
    state = parsed["hooks"]["state"]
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
        digest = "sha256:" + hashlib.sha256(compact.encode()).hexdigest()
        assert state[f"{hooks_path}:{label}:{at}:0"] == {"trusted_hash": digest}
    poll = f"{hooks_path}:pre_tool_use:1:0"
    assert written["PreToolUse"][1]["hooks"][0]["command"] == marked("guard-gh-poll")
    assert state[poll]["trusted_hash"] == trust_hash(
        "pre_tool_use", "^Bash$", "guard-gh-poll"
    )
    assert trusted_in(config) == {
        "/elsewhere/hooks.json:pre_tool_use:0:0": "sha256:foreign",
        **our_trust(hooks_path),
    }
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
