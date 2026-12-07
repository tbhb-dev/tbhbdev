"""Tests for the `tbhbdev` command's dispatch to its tools."""

import fcntl
import json
import subprocess
import sys
from hashlib import sha256
from types import SimpleNamespace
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


@pytest.mark.parametrize(
    "case",
    [
        ("unknown", "2", [], "TBHBDEV_ISSUE_WRITER must be vault or github"),
        ("github", "2", [], "GitHub writes require owner/repo#N"),
        ("github", "example/demo#2", ["--lock-held"], "accept no vault flags"),
        (None, "2", ["--if-sha", "hash"], "require TBHBDEV_ISSUE_WRITER=vault"),
        ("vault", "../outside", [], "the issue note must be inside the vault"),
    ],
)
def test_writer_rejects_invalid_routing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str | None, str, list[str], str],
) -> None:
    writer, issue_id, flags, error = case
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path / "vault"))
    if writer is None:
        monkeypatch.delenv("TBHBDEV_ISSUE_WRITER", raising=False)
    else:
        monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", writer)
    client = Mock()
    monkeypatch.setattr("tbhbdev.issue.GitHubClient", client)

    assert cli.main(["issue", "reopen", issue_id, *flags]) == 64
    assert error in capsys.readouterr().err
    client.assert_not_called()


def test_vault_writer_requires_frontmatter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "vault")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path))
    note = tmp_path / "2.md"
    before = b"Issue text without frontmatter.\n"
    note.write_bytes(before)

    digest = sha256(before).hexdigest()
    assert cli.main(["issue", "reopen", "2", "--if-sha", digest]) == 1
    assert "the issue note needs YAML frontmatter" in capsys.readouterr().err
    assert note.read_bytes() == before


def test_vault_write_without_request_id_preserves_previous_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "vault")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path))
    note = tmp_path / "2.md"
    before = b'---\nstate: closed\nlast_request_id: "prior"\n---\nIssue text.\n'
    note.write_bytes(before)

    digest = sha256(before).hexdigest()
    assert cli.main(["issue", "reopen", "2", "--if-sha", digest]) == 0
    assert note.read_bytes() == (
        b'---\nstate: open\nlast_request_id: "prior"\nversion: 1\n---\nIssue text.\n'
    )


def test_github_close_dry_run_validates_without_patching(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    client = Mock()
    client.rest.return_value = {"state": "open"}
    monkeypatch.setattr("tbhbdev.issue.GitHubClient", Mock(return_value=client))
    close_issue = Mock()
    monkeypatch.setattr("tbhbdev.issue.content.close_issue", close_issue)
    issue_id = "example/demo#2"

    command = ["issue", "update", issue_id, "--state", "closed", "--dry-run"]
    assert cli.main(command) == 0
    assert json.loads(capsys.readouterr().out) == {
        "dry_run": True,
        "issue": {"state": "closed"},
    }
    client.rest.assert_called_once_with("GET", "/repos/example/demo/issues/2")
    close_issue.assert_called_once()
    ref, reason = close_issue.call_args.args
    assert ref.path == "/repos/example/demo/issues/2"
    assert reason == "completed"
    assert close_issue.call_args.kwargs == {"client": client, "dry_run": True}


@pytest.mark.parametrize(
    ("verb", "flags", "expected"),
    [
        ("update", ["--title", "Renamed"], b'title: "Renamed"\r\nstate: closed'),
        ("comment", ["--body", "One comment"], b"One comment"),
        ("reopen", [], b"state: open\r\n"),
    ],
)
def test_writer_selects_one_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    verb: str,
    flags: list[str],
    expected: bytes,
) -> None:
    issue_id = "example/demo#2"
    note = tmp_path / f"{issue_id}.md"
    note.parent.mkdir()
    before = (
        b"---\r\ntitle: >-\r\n  Original\r\nstate: closed\r\n---\r\nIssue text.\r\n"
    )
    note.write_bytes(before)
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path))
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "vault")
    client = Mock()
    monkeypatch.setattr("tbhbdev.issue.GitHubClient", Mock(return_value=client))
    monkeypatch.setattr("tbhbdev.content.issue_client.audit", Mock())
    monkeypatch.setattr("tbhbdev.issue.visibility", Mock(return_value="PUBLIC"))
    monkeypatch.setattr("tbhbdev.issue.content.check_text", Mock())
    comment = Mock(return_value={"id": 7})
    monkeypatch.setattr("tbhbdev.issue.content.add_comment", comment)
    client.rest.return_value = {"state": "closed"}
    command = ["issue", verb, issue_id, *flags]

    flock = Mock(wraps=fcntl.flock)
    monkeypatch.setattr(fcntl, "flock", flock)
    assert cli.main(command) == 75
    stale = sha256(before.replace(b"\r\n", b"\n")).hexdigest()
    assert cli.main([*command, "--if-sha", stale]) == 75
    assert note.read_bytes() == before
    assert flock.call_count == 2
    client.rest.assert_not_called()
    comment.assert_not_called()

    digest = sha256(before).hexdigest()
    checked = [*command, "--if-sha", digest, "--request-id", "req-1"]
    assert cli.main([*checked, "--dry-run"]) == 0
    assert note.read_bytes() == before
    with (tmp_path / ".lock").open("a") as lock:
        flock(lock, fcntl.LOCK_EX)
        flock.reset_mock()
        flock.side_effect = AssertionError("caller already holds the lock")
        assert cli.main([*checked, "--lock-held"]) == 0
        flock.assert_not_called()
    after = note.read_bytes()
    assert after.count(expected) == 1
    assert b"version: 1\r\n" in after
    assert b'last_request_id: "req-1"\r\n' in after

    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    assert cli.main(command) == 0
    assert note.read_bytes() == after
    if verb == "comment":
        comment.assert_called_once()
    else:
        payload = {"title": "Renamed"} if verb == "update" else {"state": "open"}
        client.rest.assert_any_call("PATCH", "/repos/example/demo/issues/2", payload)


_CREATE_REPO = "tbhb-dev/tbhbdev"
_CREATE_REQUEST = "12345678-1234-4234-8234-123456789abc"
_CREATE_CLIENT = "tbhbdev.pull_request.issue_creation.GitHubClient"


@pytest.fixture
def create_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    body = tmp_path / "body.md"
    body.write_text("criteria:\n- Reports reach readers\n", encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    monkeypatch.setattr("tbhbdev.content.issues._scan", Mock())
    return [
        "issue",
        "create",
        "--repo",
        _CREATE_REPO,
        "--type",
        "Chore",
        "--title",
        "Send reports to readers",
        "--body-file",
        str(body),
        "--label",
        "reports",
        "--label",
        "delivery",
    ]


@pytest.mark.parametrize(
    "case",
    [
        (None, {}),
        ("title", {"title": "wrong"}),
        ("type", {"type": "wrong"}),
        ("labels", {"labels": [{"name": "delivery"}, {"name": "wrong"}]}),
        ("labels", {"labels": ["reports", {"name": "delivery"}]}),
        ("labels", {"labels": None}),
        ("UUID", {"body": "wrong"}),
        ("UUID", {"body": None}),
    ],
)
def test_create_github_reserves_and_verifies_issue(
    create_args: list[str],
    case: tuple[str | None, dict[str, object]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    field, mutation = case
    base = f"/repos/{_CREATE_REPO}"
    calls: list[tuple[str, str]] = []
    created: dict[str, object] = {}

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        calls.append((method, path))
        if path == base:
            return {"full_name": _CREATE_REPO, "visibility": "public"}
        if method == "POST":
            assert payload is not None
            assert payload["title"] == "Send reports to readers"
            assert payload["type"] == "Chore"
            assert payload["labels"] == ["reports", "delivery"]
            assert _CREATE_REQUEST in str(payload["body"])
            [reservation] = (tmp_path / "journal").glob("req-*.json")
            record = json.loads(reservation.read_text(encoding="utf-8"))
            assert record["request_id"] == _CREATE_REQUEST
            assert record["status"] == "pending"
            created.update(
                payload,
                number=7,
                type={"name": "Chore"},
                labels=[{"name": "delivery"}, {"name": "reports"}],
            )
            return {"number": 7}
        return created | mutation

    monkeypatch.setattr(_CREATE_CLIENT, lambda: SimpleNamespace(rest=rest))
    command = [
        *create_args,
        "--reason",
        "Track delivery",
        "--request-id",
        _CREATE_REQUEST,
        "--json",
    ]

    assert cli.main(command) == (0 if field is None else 1)
    captured = capsys.readouterr()
    receipt = json.loads(captured.out)
    assert calls == [
        ("GET", base),
        ("POST", f"{base}/issues"),
        ("GET", f"{base}/issues/7"),
    ]
    assert receipt["request_id"] == _CREATE_REQUEST
    assert receipt["issue_id"] == f"{_CREATE_REPO}#7"
    if field is None:
        assert receipt["status"] == "completed"
        assert receipt["pending_steps"] == []
        assert captured.err == ""
        audit = json.loads((tmp_path / "audit.jsonl").read_text(encoding="utf-8"))
        assert audit["caller"] == "tbhbdev issue create: Track delivery"
    else:
        assert receipt["status"] == "pending"
        assert receipt["pending_steps"] == ["verify_issue"]
        assert f"verification failed for {field}" in captured.err

    calls.clear()
    mutation = {}
    assert cli.main(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "completed"
    assert calls == [("GET", base), ("GET", f"{base}/issues/7")]


@pytest.mark.parametrize(
    "case",
    [("vault", [], "local vault"), ("github", ["--type", "Incident"], "separate app")],
)
def test_create_refuses_before_opening_github_client(
    create_args: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, list[str], str],
) -> None:
    writer, flags, error = case
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", writer)
    client = Mock()
    monkeypatch.setattr(_CREATE_CLIENT, client)

    assert (
        cli.main([*create_args, *flags, "--request-id", _CREATE_REQUEST, "--json"]) == 1
    )
    client.assert_not_called()
    captured = capsys.readouterr()
    receipt = json.loads(captured.out)
    assert receipt["request_id"] == _CREATE_REQUEST
    assert receipt["issue_id"] is None
    assert receipt["pending_steps"][0] == "create_issue"
    assert error in captured.err


@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_create_dry_run(
    create_args: list[str],
    flags: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = Mock()
    client.rest.return_value = {"full_name": _CREATE_REPO, "visibility": "public"}
    monkeypatch.setattr(_CREATE_CLIENT, Mock(return_value=client))
    assert cli.main([*create_args, "--dry-run", *flags]) == 0
    output = json.loads(capsys.readouterr().out)
    preview = output["preview"] if flags else output
    assert preview["type"] == "Chore"
    assert "<!-- tbhbdev-issue-id:" in preview["body"]
    client.rest.assert_called_once_with("GET", f"/repos/{_CREATE_REPO}")
    assert not (tmp_path / "journal").exists()


def test_create_task_links_parent_and_prints_issue(
    create_args: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "body.md").write_text(
        "verification:\n- Reports reach readers\n", encoding="utf-8"
    )
    marker = f"<!-- tbhbdev-issue-id:{_CREATE_REQUEST} -->"
    client = Mock()
    client.rest.side_effect = [
        {"full_name": _CREATE_REPO, "visibility": "public"},
        {"type": {"name": "Feature"}},
        {"number": 7},
        {
            "title": "Send reports to readers",
            "type": {"name": "Task"},
            "labels": [{"name": "reports"}, {"name": "delivery"}],
            "body": marker,
        },
    ]
    monkeypatch.setattr(_CREATE_CLIENT, Mock(return_value=client))
    link = Mock()
    monkeypatch.setattr("tbhbdev.content.issues.link_sub_issue", link)
    assert (
        cli.main(
            [
                *create_args,
                "--type",
                "Task",
                "--parent",
                "3",
                "--request-id",
                _CREATE_REQUEST,
            ]
        )
        == 0
    )
    client.rest.assert_any_call("GET", f"/repos/{_CREATE_REPO}/issues/3")
    link.assert_called_once()
    assert [ref.issue_id for ref in link.call_args.args] == [
        f"{_CREATE_REPO}#3",
        f"{_CREATE_REPO}#7",
    ]
    assert capsys.readouterr().out == f"https://github.com/{_CREATE_REPO}/issues/7\n7\n"


@pytest.mark.parametrize(
    ("flags", "error"),
    [
        (["--repo", "example/demo", "--json"], "require --repo"),
        (["--request-id", "12345678-1234-1234-8234-123456789abc"], "UUID v4 or v7"),
    ],
)
def test_create_rejects_invalid_flags(
    create_args: list[str],
    flags: list[str],
    error: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit, match=r"^2$"):
        cli.main([*create_args, *flags])
    assert error in capsys.readouterr().err


def test_create_other_repo_uses_existing_writer(
    create_args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    trailer = Mock()
    write = Mock(return_value=0)
    monkeypatch.setattr("tbhbdev.pull_request.close.trailer", trailer)
    monkeypatch.setattr("tbhbdev.pull_request.close.write_issue", write)
    assert cli.main([*create_args, "--repo", "example/demo"]) == 0
    trailer.assert_called_once()
    assert write.call_args.args[0].repo == "example/demo"


def test_create_reports_github_command_failure(
    create_args: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = Mock()
    client.rest.side_effect = subprocess.CalledProcessError(3, "gh", stderr="denied\n")
    monkeypatch.setattr(_CREATE_CLIENT, Mock(return_value=client))
    assert cli.main(create_args) == 3
    assert capsys.readouterr() == ("", "denied\n")
