"""Tests for the command registry and dispatch."""

import json
import re
import shlex
from importlib import import_module

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import command, command_modules
from tbhbdev.command_table import CommandTable
from tbhbdev.install import hooks


def registered_commands(config: object) -> list[list[str]]:
    """The arguments of every Python hook command in a harness configuration."""
    lines = re.findall(r'"command": "([^"]*)"', json.dumps(config))
    words = [shlex.split(line.removesuffix(hooks.MARK)) for line in lines]
    return [argv[1:] for argv in words if argv[0] == "tbhbdev"]


def dispatch(argv: list[str], prog: str) -> int:
    """Run the registered command argv names, as the CLI does."""
    return command.COMMANDS[argv[0]](argv[1:], f"{prog} {argv[0]}")


HOOKS = sorted(
    {
        tuple(argv)
        for config in (hooks.claude_hooks(), hooks.codex_hooks(), hooks.agy_hooks())
        for argv in registered_commands(config)
    }
)


def test_command_table() -> None:
    names = """
        agent agent-env brief build-ledger cutover-report gh-app gh-shim
        guard-agent-model guard-gh-config-dir guard-gh-poll guard-gh-pr guard-op
        guard-scripts host
        identity install
        merge merge-queue-remove
        monorepo pr pre-push-guard quota-protocol repo review run run-stop-hook
        session-context state-guard verify-range version-check worktree-sweep
    """
    table = command.COMMAND_MODULES
    assert (
        command.COMMANDS.keys()
        == table.keys() - {"issue", "host-version-repair"}
        == set(names.split())
    )
    modules = {
        import_module(getattr(command_modules, name).__name__)
        for name in command_modules.__all__
    }
    resolved = set()
    for module_name, function_name in table.values():
        module = import_module(module_name)
        assert callable(getattr(module, function_name))
        resolved.add(module)
    assert resolved == modules


def test_dispatch_guard(mocker: MockerFixture) -> None:
    run = mocker.patch.object(
        command_modules.guard_gh_pr, "main", autospec=True, return_value=7
    )
    assert dispatch(["guard-gh-pr", "--help"], "p") == 7
    run.assert_called_once_with()


def test_dispatch_host_version_repair(mocker: MockerFixture) -> None:
    run = mocker.patch.object(
        command_modules.version_repair, "main", autospec=True, return_value=5
    )
    assert dispatch(["host", "version", "repair"], "p") == 5
    run.assert_called_once_with([], "p host version repair")


def test_dispatch_host_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        dispatch(["host", "--help"], "p")
    assert exc.value.code == 0
    assert capsys.readouterr().out.startswith("usage: p host ")


def test_dispatch_merge_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        dispatch(["merge", "--help"], "p")
    assert exc.value.code == 0
    assert capsys.readouterr().out.startswith("usage: p merge ")


def test_dispatch_agent_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert dispatch(["agent", "--help"], "p") == 0
    assert capsys.readouterr().out.startswith("usage: p agent ")


def test_dispatch_quota_protocol(capsys: pytest.CaptureFixture[str]) -> None:
    assert dispatch(["quota-protocol"], "p") == 0
    assert capsys.readouterr() == ("1\n", "")
    assert command_modules.gh_shim.quota_protocol(["extra"], "p") == 2
    assert "usage: p" in capsys.readouterr().err


def test_missing_command_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(command.COMMAND_MODULES, "agent", ("missing_module", "main"))
    assert dispatch(["agent", "--help"], "p") == 1
    assert capsys.readouterr() == ("", "p agent: cannot load module 'missing_module'\n")


def test_missing_dependency_still_raises(mocker: MockerFixture) -> None:
    error = ModuleNotFoundError(name="missing_dependency")
    mocker.patch.object(
        command.importlib, "import_module", autospec=True, side_effect=error
    )
    with pytest.raises(ModuleNotFoundError) as exc:
        dispatch(["agent", "--help"], "p")
    assert exc.value is error


def test_registered_hooks_resolve() -> None:
    assert HOOKS
    for argv in HOOKS:
        module_name, function_name = command.COMMAND_MODULES[argv[0]]
        assert callable(getattr(import_module(module_name), function_name))


@pytest.mark.parametrize("argv", HOOKS, ids=" ".join)
def test_hook_that_cannot_import_blocks(
    argv: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setitem(command.COMMAND_MODULES, argv[0], ("missing_module", "main"))
    assert dispatch(list(argv), "p") == 2
    error = "ModuleNotFoundError: No module named 'missing_module'"
    assert capsys.readouterr() == ("", f"p {argv[0]}: cannot start: {error}\n")


def test_hook_without_entry_function_blocks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entry = ("tbhbdev.guard.op.command", "missing_function")
    monkeypatch.setitem(command.COMMAND_MODULES, "guard-op", entry)
    assert dispatch(["guard-op"], "p") == 2
    assert capsys.readouterr().err.startswith("p guard-op: cannot start: Attribute")


def test_pr_create_keeps_exit_1_on_a_missing_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(command.COMMAND_MODULES, "pr", ("missing_module", "main"))
    assert dispatch(["pr", "create"], "p") == 1
    assert capsys.readouterr() == ("", "p pr: cannot load module 'missing_module'\n")


def sample_command(_argv: list[str], _prog: str) -> int:
    return 0


def replacement_command(_argv: list[str], _prog: str) -> int:
    return 1


def test_membership_iteration_and_length_do_not_load() -> None:
    loaded: list[str] = []
    table = CommandTable({"a": lambda: (loaded.append("a"), sample_command)[1]})
    assert "a" in table
    assert "missing" not in table
    assert list(table) == ["a"]
    assert len(table) == 1
    assert table.get("missing") is None
    assert loaded == []
    assert table["a"] is sample_command
    assert loaded == ["a"]


def test_overrides_and_deletion_work_without_loading_other_entries() -> None:
    loaded: list[str] = []
    table = CommandTable(
        {
            "a": lambda: (loaded.append("a"), sample_command)[1],
            "b": lambda: (loaded.append("b"), sample_command)[1],
        }
    )
    table["extra"] = replacement_command
    assert "extra" in table
    assert len(table) == 3
    assert set(table) == {"a", "b", "extra"}
    assert table["extra"] is replacement_command
    assert loaded == []

    table["a"] = replacement_command
    assert len(table) == 3
    assert table["a"] is replacement_command
    assert loaded == []

    del table["extra"]
    assert "extra" not in table
    assert len(table) == 2

    del table["a"]
    assert table["a"] is sample_command
    assert loaded == ["a"]

    with pytest.raises(KeyError):
        _ = table["nope"]
