"""Check the tbhbdev install roles build the command from the monorepo."""

from pathlib import Path

import yaml

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLES = ROOT / "ansible/roles"
OPS = ROLES / "ops_tbhbdev"
WORKSPACE = ROLES / "agent_workspace"
MONOREPO = "https://github.com/tbhb-dev/tbhbdev"
SUBDIRECTORY = "#subdirectory=factory/cli"


def _load(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _install_argv(path: Path, flag: str) -> list[str]:
    [task] = [
        t
        for t in _load(path)
        if flag in str(t.get("ansible.builtin.command", {}).get("argv", ""))
    ]
    return task["ansible.builtin.command"]["argv"]


def test_ops_source_is_the_monorepo() -> None:
    assert _load(OPS / "defaults/main.yml")["ops_tbhbdev_source"] == MONOREPO


def test_ops_install_builds_the_cli_subdirectory() -> None:
    argv = _install_argv(OPS / "tasks/main.yml", "ops_tbhbdev_source")
    assert argv[-1].endswith(SUBDIRECTORY)


def test_workspace_checkout_is_the_monorepo_clone() -> None:
    tools = _load(WORKSPACE / "defaults/main.yml")["agent_workspace_tools"]
    assert tools.endswith("/github.com/tbhb-dev/tbhbdev")


def test_workspace_install_builds_the_cli_subdirectory() -> None:
    argv = _install_argv(WORKSPACE / "tasks/tbhbdev.yml", "git+file://")
    assert argv[-1].endswith(SUBDIRECTORY)


def test_no_default_names_the_standalone_tools_repository() -> None:
    files = [OPS / "defaults/main.yml", WORKSPACE / "defaults/main.yml"]
    assert [f for f in files if "tbhb-dev/tools" in f.read_text()] == []
