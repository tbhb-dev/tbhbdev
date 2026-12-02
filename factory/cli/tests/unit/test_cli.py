"""Tests for the `tbhbdev` command's dispatch to its tools."""

import json
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli

if TYPE_CHECKING:
    from pathlib import Path

USAGE = cli.usage(cli.TOOLS)


@pytest.fixture(autouse=True)
def clean_stamp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TBHBDEV_RUN_LOG", raising=False)
    monkeypatch.delenv("TBHBDEV_RUN_STAMP_DIR", raising=False)


def test_no_arguments_prints_usage_to_stderr_and_fails(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main([]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == USAGE


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_prints_usage_to_stdout(
    flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([flag]) == 0
    captured = capsys.readouterr()
    assert captured.out == USAGE
    assert captured.err == ""


def test_usage_lists_every_tool() -> None:
    for name in cli.TOOLS:
        assert f"  {name}\n" in USAGE


@pytest.mark.parametrize("name", ["nope", "host"])
def test_unknown_tool_fails_with_usage(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([name, "x"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"tbhbdev: unknown tool {name!r}\n{USAGE}"


def test_tool_gets_the_rest_of_argv_and_its_program_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[str], str]] = []

    def tool(argv: list[str], prog: str) -> int:
        calls.append((argv, prog))
        return 7

    monkeypatch.setitem(cli.TOOLS, "fake", tool)
    assert cli.main(["fake", "a", "--b"]) == 7
    assert calls == [(["a", "--b"], "tbhbdev fake")]


def test_main_reads_sys_argv_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["tbhbdev", "--help"])
    assert cli.main() == 0


def test_module_entry_point_runs_the_command(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "tbhbdev", "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout == USAGE


def test_every_tool_resolves_to_a_callable() -> None:
    for name in cli.TOOLS:
        assert callable(cli.TOOLS[name])


# Events from factory/cli/tests/unit/bazel/testdata/cached.jsonl.
BAZEL_EVENTS = (
    '{"started":{"command":"test"}}\n'
    '{"structuredCommandLine":{"commandLineLabel":"original","sections":'
    '[{"sectionLabel":"residual","chunkList":{"chunk":'
    '["//factory/cli/tests/unit:small"]}}]}}\n'
    '{"testSummary":{"totalRunCount":1,"overallStatus":"PASSED","totalNumCached":1}}\n'
    '{"finished":{"exitCode":{"name":"SUCCESS"}}}\n'
)


def test_bazel_is_a_tool() -> None:
    assert "bazel" in cli.TOOLS


def test_bazel_wrapper_is_a_tool() -> None:
    assert "bazel-wrapper" in cli.TOOLS


def test_bazel_summarizes_a_build_event_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "events.jsonl"
    path.write_text(BAZEL_EVENTS, encoding="utf-8")

    assert cli.main(["bazel", str(path)]) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    assert len(captured.out.splitlines()) == 1
    summary = json.loads(captured.out)
    assert summary["command"] == "test"
    assert summary["patterns"] == ["//factory/cli/tests/unit:small"]


def test_bazel_without_a_path_names_the_tool_in_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["bazel"])

    assert exit_info.value.code == 2
    assert capsys.readouterr().err.startswith("usage: tbhbdev bazel ")


def test_identity_trailer_does_not_import_unrelated_modules(tmp_path: Path) -> None:
    forbidden = (
        "tbhbdev.adr",
        "tbhbdev.agent.command",
        "tbhbdev.content.issues",
        "tbhbdev.cue_runtime",
        "httpx2",
        "jsonschema",
        "markdown_it",
    )
    script = (
        "import sys; from tbhbdev.cli import main; "
        "assert main(['alpha', 'identity', 'trailer', '--dry-run']) == 0; "
        "assert 'tbhbdev.identity.dispatcher' in sys.modules; "
        f"loaded = [m for m in {forbidden!r} if m in sys.modules]; "
        "assert not loaded, f'unexpected imports: {loaded}'"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_help_does_not_import_any_tool_modules(tmp_path: Path) -> None:
    forbidden = (
        "tbhbdev.admin",
        "tbhbdev.adr",
        "tbhbdev.agy",
        "tbhbdev.alpha",
        "tbhbdev.analytics",
        "tbhbdev.bazel",
        "tbhbdev.cue_runtime",
        "tbhbdev.issue",
        "tbhbdev.secret",
        "tbhbdev.version",
    )
    script = (
        "import sys; from tbhbdev.cli import main; "
        "assert main(['--help']) == 0; "
        f"loaded = [m for m in {forbidden!r} if m in sys.modules]; "
        "assert not loaded, f'unexpected imports: {loaded}'"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_main_records_build_stamp_without_changing_tool_outcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    log = tmp_path / "run.log"
    monkeypatch.setenv("TBHBDEV_RUN_LOG", str(log))
    monkeypatch.setenv("TBHBDEV_RUN_STAMP_DIR", str(tmp_path / "stamps"))

    def tool(_argv: list[str], _prog: str) -> int:
        sys.stdout.write("tool output\n")
        return 7

    monkeypatch.setitem(cli.TOOLS, "fake", tool)

    assert cli.main(["fake", "arg"]) == 7
    captured = capsys.readouterr()
    assert captured.out == "tool output\n"
    assert captured.err == ""
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("hook-build: kind=fake commit=")
