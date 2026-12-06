"""Tests for the `tbhbdev` command's dispatch to its tools."""

import json
import subprocess
import sys
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev import cli
from tbhbdev.self_improve import command as self_improve
from tbhbdev.self_improve import records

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


@pytest.mark.parametrize("name", ["nope", "unknown-tool"])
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


@pytest.mark.parametrize(
    ("args", "usage"),
    [
        (["conform"], "loop conform LOOP"),
        (["self-improve", "--bogus"], "loop self-improve"),
    ],
)
def test_factory_loop_usage(
    args: list[str], usage: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["factory", "loop", *args]) == 64
    assert usage in capsys.readouterr().err


LOKI = "http://loki.invalid"
NOW = "2026-12-01T00:00:00Z"
LATER = "2026-12-02T00:00:00Z"
SIGNAL: records.Signal = {
    "trigger": "repeated-failure",
    "subject": "//factory/cli:Lint",
    "count": 3,
}
RECORD_ID = "repeated-failure-factory-cli-lint"


@pytest.fixture
def loki_post(monkeypatch: pytest.MonkeyPatch) -> Mock:
    post = Mock()
    monkeypatch.setenv("TBHBDEV_LOKI_URL", LOKI)
    monkeypatch.setattr(self_improve.httpx2, "post", post)
    return post


def run_self_improve(path: Path, *flags: str) -> int:
    return cli.main(
        [
            "factory",
            "loop",
            "self-improve",
            *flags,
            "--signals",
            str(path / "signals.json"),
            "--records",
            str(path / "records"),
        ]
    )


def test_self_improve_candidate_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loki_post: Mock
) -> None:
    monkeypatch.setattr(self_improve, "now", lambda: NOW)
    monkeypatch.setattr(self_improve.time, "time_ns", lambda: 42)
    signals = tmp_path / "signals.json"
    signals.write_text(json.dumps([SIGNAL, {**SIGNAL, "subject": "tests", "count": 2}]))
    directory = tmp_path / "records"
    opened = {
        "id": RECORD_ID,
        "trigger": SIGNAL["trigger"],
        "subject": SIGNAL["subject"],
        "state": "candidate",
        "opened_at": NOW,
        "updated_at": NOW,
        "evidence": 3,
    }
    assert run_self_improve(tmp_path, "--once") == 0
    assert (directory / f"{RECORD_ID}.json").is_file()
    assert records.load(directory) == [opened]
    event = {
        "id": RECORD_ID,
        "trigger": SIGNAL["trigger"],
        "subject": SIGNAL["subject"],
    }
    loki_post.assert_called_once_with(
        f"{LOKI}/loki/api/v1/push",
        json={
            "streams": [
                {
                    "stream": {"job": "self-improve"},
                    "values": [
                        ["42", json.dumps({**event, "from": "none", "to": "candidate"})]
                    ],
                }
            ]
        },
        timeout=self_improve.TIMEOUT,
    )
    loki_post.return_value.raise_for_status.assert_called_once_with()
    assert run_self_improve(tmp_path) == run_self_improve(tmp_path, "--check") == 0
    assert records.load(directory) == [opened]
    assert loki_post.call_count == 1

    signals.write_text("[]")
    monkeypatch.setattr(self_improve, "now", lambda: LATER)
    assert run_self_improve(tmp_path) == 0
    assert records.load(directory) == [
        {**opened, "state": "withdrawn", "updated_at": LATER}
    ]
    signals.write_text(json.dumps([{**SIGNAL, "count": 4}]))
    reopened_at = "2026-12-03T00:00:00Z"
    monkeypatch.setattr(self_improve, "now", lambda: reopened_at)
    assert run_self_improve(tmp_path) == 0
    assert records.load(directory) == [
        {**opened, "updated_at": reopened_at, "evidence": 4}
    ]
    entries = [
        json.loads(call.kwargs["json"]["streams"][0]["values"][0][1])
        for call in loki_post.call_args_list
    ]
    assert entries[1:] == [
        {**event, "from": "candidate", "to": "withdrawn"},
        {**event, "from": "withdrawn", "to": "candidate"},
    ]


@pytest.mark.parametrize("mode", [("--dry-run", 0), ("--check", 1)])
def test_self_improve_read_only(
    mode: tuple[str, int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    loki_post: Mock,
) -> None:
    flag, status = mode
    (tmp_path / "signals.json").write_text(json.dumps([SIGNAL]))
    assert run_self_improve(tmp_path, flag) == status
    monkeypatch.delenv("TBHBDEV_LOKI_URL")
    assert run_self_improve(tmp_path, flag) == status
    assert capsys.readouterr().out == f"{RECORD_ID} none -> candidate\n" * 2
    assert not (tmp_path / "records").exists()
    loki_post.assert_not_called()


@pytest.mark.parametrize(
    ("signals", "error"), [(None, "cannot read input"), ("vibes", "unknown trigger")]
)
def test_self_improve_unreadable_input(
    signals: str | None, error: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    if signals:
        (tmp_path / "signals.json").write_text(
            json.dumps([{**SIGNAL, "trigger": signals}])
        )
    assert run_self_improve(tmp_path, "--check") == 2
    assert error in capsys.readouterr().err


def test_self_improve_missing_loki_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TBHBDEV_LOKI_URL", raising=False)
    assert run_self_improve(tmp_path) == 2
    assert "TBHBDEV_LOKI_URL is not set" in capsys.readouterr().err
    assert not (tmp_path / "records").exists()


def test_self_improve_failed_send_keeps_record_unwritten(
    tmp_path: Path, loki_post: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "signals.json").write_text(json.dumps([SIGNAL]))
    loki_post.configure_mock(side_effect=OSError)
    assert run_self_improve(tmp_path) == 2
    assert "Loki event failed" in capsys.readouterr().err
    assert not (tmp_path / "records").exists()


def test_self_improve_rejects_invalid_record_transition() -> None:
    record = records.open_candidate(SIGNAL, NOW)
    with pytest.raises(ValueError, match="no row candidate -> candidate"):
        records.move(record, "candidate", LATER)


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
        "assert main(['identity', 'trailer', '--dry-run']) == 0; "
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


def test_relations_audit_resolves_closed_and_archived_endpoints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = tmp_path / "snapshot.json"
    children = [
        {"id": f"child-{i}", "state": "open", "parent": "p100"} for i in range(100)
    ]
    payload = {
        "issues": [
            {"id": "p100", "state": "open"},
            *children,
            {
                "id": "open-1",
                "state": "open",
                "blocked_by": ["closed-1", "archived-1"],
                "parent": "plan-1",
            },
            {"id": "plan-1", "state": "open"},
            {"id": "closed-1", "state": "closed"},
            {"id": "archived-1", "state": "archived"},
        ]
    }
    snapshot.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["issue", "relations-audit", str(snapshot)]) == 0
    assert capsys.readouterr() == (f"Audited {len(payload['issues'])} issues.\n", "")


def test_relations_audit_reports_cycle_dangling_blocker_and_child_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = tmp_path / "snapshot.json"
    children = [
        {"id": f"child-{i}", "state": "open", "parent": "p101"} for i in range(101)
    ]
    payload = {
        "issues": [
            {"id": "p101", "state": "open"},
            *children,
            {"id": "c1", "state": "open", "blocked_by": ["c2"]},
            {"id": "c2", "state": "open", "blocked_by": ["c1", "c1"]},
            {"id": "d1", "state": "open", "blocked_by": ["missing-blocker"]},
        ]
    }
    snapshot.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["issue", "relations-audit", str(snapshot)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 3
    assert "Refused d1: unresolved blocker missing-blocker (count 1)" in lines
    assert "Refused c1: blocked-by cycle: c1 -> c2 -> c1 (count 1)" in lines
    assert "Refused p101: parent exceeds 100 children (count 101)" in lines


def test_relations_audit_reports_restricted_endpoints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = tmp_path / "snapshot.json"
    payload = {
        "issues": [
            {
                "id": "open-1",
                "state": "open",
                "blocked_by": ["secret-1"],
                "parent": "secret-2",
            },
            {"id": "secret-1", "state": "open", "restricted": True},
            {"id": "secret-2", "state": "closed", "restricted": True},
        ]
    }
    snapshot.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["issue", "relations-audit", str(snapshot)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "Refused open-1: restricted endpoint secret-1 (count 1)",
        "Refused open-1: restricted endpoint secret-2 (count 1)",
    ]


@pytest.mark.parametrize(
    "content",
    [
        None,
        "{not json",
        json.dumps({"incomplete": True, "issues": []}),
        json.dumps({"issues": "not-a-list"}),
        json.dumps({"issues": [{"id": "a"}, {"id": "a"}]}),
        json.dumps({"issues": [{"id": "a", "blocked_by": "bad"}]}),
        "[]",
        json.dumps({"issues": ["not-an-object"]}),
        json.dumps({"issues": [{}]}),
        json.dumps({"issues": [{"id": "a", "parent": 1}]}),
        json.dumps({"issues": [{"id": "a", "restricted": "yes"}]}),
        json.dumps({"issues": [{"id": "a", "blocked_by": [""]}]}),
    ],
)
def test_relations_audit_unreadable_snapshot_returns_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str | None
) -> None:
    snapshot = tmp_path / "snapshot.json"
    if content is not None:
        snapshot.write_text(content, encoding="utf-8")
    assert cli.main(["issue", "relations-audit", str(snapshot)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot read issue snapshot" in captured.err
