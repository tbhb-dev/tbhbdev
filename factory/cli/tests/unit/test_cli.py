"""Tests for the `tbhbdev` command's dispatch to its tools."""

import fcntl
import json
import subprocess
import sys
from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import cli, secret
from tbhbdev.content import issue_client, issue_roll_up, issues
from tbhbdev.content.issues import TransitionContext
from tbhbdev.content_model import Json
from tbhbdev.self_improve import command as self_improve
from tbhbdev.self_improve import records

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType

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


@pytest.mark.parametrize("name", ["nope", "unknown-tool", "agy"])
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


def test_the_secret_command_is_registered() -> None:
    assert cli.TOOLS["secret"] is secret.main


# Events from factory/cli/tests/unit/bazel/testdata/cached.jsonl.
BAZEL_EVENTS = (
    '{"started":{"command":"test"}}\n'
    '{"structuredCommandLine":{"commandLineLabel":"original","sections":'
    '[{"sectionLabel":"residual","chunkList":{"chunk":'
    '["//factory/cli/tests/unit:small"]}}]}}\n'
    '{"testSummary":{"totalRunCount":1,"overallStatus":"PASSED","totalNumCached":1}}\n'
    '{"finished":{"exitCode":{"name":"SUCCESS"}}}\n'
)


def test_secret_is_a_tool() -> None:
    assert "secret" in cli.TOOLS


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
def loki_post(monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture) -> MockType:
    monkeypatch.setenv("TBHBDEV_LOKI_URL", LOKI)
    return mocker.patch.object(self_improve.httpx2, "post", autospec=True)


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
    tmp_path: Path, mocker: MockerFixture, loki_post: MockType
) -> None:
    now = mocker.patch.object(self_improve, "now", autospec=True, return_value=NOW)
    mocker.patch.object(self_improve.time, "time_ns", autospec=True, return_value=42)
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
    now.return_value = LATER
    assert run_self_improve(tmp_path) == 0
    assert records.load(directory) == [
        {**opened, "state": "withdrawn", "updated_at": LATER}
    ]
    signals.write_text(json.dumps([{**SIGNAL, "count": 4}]))
    reopened_at = "2026-12-03T00:00:00Z"
    now.return_value = reopened_at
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
    loki_post: MockType,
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
    tmp_path: Path, loki_post: MockType, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "signals.json").write_text(json.dumps([SIGNAL]))
    loki_post.side_effect = OSError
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
        "tbhbdev.agent.run_host.agy",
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
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str | None, str, list[str], str],
) -> None:
    writer, issue_id, flags, error = case
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path / "vault"))
    if writer is None:
        monkeypatch.delenv("TBHBDEV_ISSUE_WRITER", raising=False)
    else:
        monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", writer)
    client = mocker.patch("tbhbdev.issue.GitHubClient", autospec=True)

    assert cli.main(["issue", "reopen", issue_id, *flags]) == 64
    assert error in capsys.readouterr().err
    client.assert_not_called()


def test_issue_reports_invalid_store_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", "")

    assert cli.main(["issue", "list"]) == 64
    assert capsys.readouterr() == (
        "",
        "tbhbdev issue: TBHBDEV_ISSUE_STORE must be a non-blank path\n",
    )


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


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(("update", "title", True), id="title-vale"),
        pytest.param(("update", "title", False), id="title-secret"),
        pytest.param(("comment", "body", False), id="body-secret"),
    ],
)
def test_vault_refuses_text_before_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, bool],
) -> None:
    verb, field, vale_refusal = case
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "vault")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path))
    vale = mocker.patch("tbhbdev.issue_title.refuse_vale", autospec=True)
    scan = mocker.patch("tbhbdev.content.issues.scan_secrets", autospec=True)
    guard = vale if vale_refusal else scan
    guard.side_effect = issues.Refused("Issue text refused.")
    note = tmp_path / "2.md"
    before = b"---\nstate: open\n---\nIssue text.\n"
    note.write_bytes(before)

    text = "Proposed text."
    digest = sha256(before).hexdigest()
    assert cli.main(["issue", verb, "2", f"--{field}", text, "--if-sha", digest]) == 1
    assert "Issue text refused." in capsys.readouterr().err
    assert note.read_bytes() == before
    vale.assert_called_once_with(text if field == "title" else None)
    if vale_refusal:
        scan.assert_not_called()
    else:
        scan.assert_called_once_with(text, f"issue {field}", "PUBLIC")


def test_github_close_dry_run_validates_without_patching(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    client = mocker.patch("tbhbdev.issue.GitHubClient", autospec=True).return_value
    client.rest.return_value = {"state": "open"}
    close_issue = mocker.patch("tbhbdev.issue.content.close_issue", autospec=True)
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
    "case",
    [
        ("update", ["--title", "Renamed"], b'title: "Renamed"\r\nstate: closed'),
        ("comment", ["--body", "One comment"], b"One comment"),
        ("reopen", [], b"state: open\r\n"),
    ],
)
def test_writer_selects_one_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    case: tuple[str, list[str], bytes],
) -> None:
    verb, flags, expected = case
    issue_id = "example/demo#2"
    note = tmp_path / f"{issue_id}.md"
    note.parent.mkdir()
    before = (
        b"---\r\ntitle: >-\r\n  Original\r\nstate: closed\r\n---\r\nIssue text.\r\n"
    )
    note.write_bytes(before)
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path))
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "vault")
    mocker.patch("tbhbdev.content.issues.scan_secrets", autospec=True)
    client = mocker.patch("tbhbdev.issue.GitHubClient", autospec=True).return_value
    mocker.patch("tbhbdev.content.issue_client.audit", autospec=True)
    mocker.patch("tbhbdev.issue_title.visibility", autospec=True, return_value="PUBLIC")
    mocker.patch("tbhbdev.issue_title.content.check_text", autospec=True)
    mocker.patch("tbhbdev.issue_title.pr_prose.lint", autospec=True, return_value=[])
    comment = mocker.patch(
        "tbhbdev.issue.content.add_comment", autospec=True, return_value={"id": 7}
    )
    client.rest.return_value = {"state": "closed"}
    command = ["issue", verb, issue_id, *flags]

    flock = mocker.patch.object(fcntl, "flock", autospec=True, side_effect=fcntl.flock)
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


def test_github_title_update_refuses_a_vale_error_before_any_request(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    client = mocker.patch("tbhbdev.issue.GitHubClient", autospec=True).return_value
    lint = mocker.patch(
        "tbhbdev.issue_title.pr_prose.lint",
        autospec=True,
        return_value=[(1, "vale Vale.Avoid: do not use this")],
    )

    command = ["issue", "update", "example/demo#2", "--title", "Bad title"]
    assert cli.main(command) == 1
    assert "vale Vale.Avoid: do not use this" in capsys.readouterr().err
    assert lint.call_args.args[0] == ["Bad title"]
    client.rest.assert_not_called()


def test_github_title_update_refuses_when_vale_cannot_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    client = mocker.patch("tbhbdev.issue.GitHubClient", autospec=True).return_value
    mocker.patch(
        "tbhbdev.issue_title.pr_prose.lint",
        autospec=True,
        side_effect=SystemExit("no vale"),
    )

    command = ["issue", "update", "example/demo#2", "--title", "Fine title"]
    assert cli.main(command) == 1
    assert "cannot lint the issue title: no vale" in capsys.readouterr().err
    client.rest.assert_not_called()


uses_env = pytest.mark.usefixtures("private_issue_scans")

WORK_STATUS: Json = {
    "id": "F_WS",
    "name": "Work status",
    "options": [{"id": status, "name": status} for status in issues.OPEN_WORK_STATUSES],
}

API = "https://api.github.com/repos/example/demo/issues"
# number: (type, parent, state, Work status, Readiness)
TREE = {
    1: ("Initiative", None, "open", "Todo", "Ready"),
    2: ("Epic", 1, "open", "Todo", "Ready"),
    3: ("Feature", 2, "open", "Todo", "Ready"),
    4: ("Task", 3, "open", "Todo", "Ready"),
    5: ("Epic", 1, "open", "Todo", "Ready"),
    6: ("Task", 5, "open", "Todo", "Ready"),
    7: ("Epic", 1, "open", "Backlog", "Ready"),
    8: ("Task", 7, "closed", "In progress", "Ready"),
    9: ("Epic", 1, "open", "Todo", "Draft"),
    10: ("Task", 9, "open", "In review", "Ready"),
    11: ("Epic", 1, "open", "In progress", "Ready"),
    12: ("Task", 11, "open", "In progress", "Ready"),
}


@dataclass
class TreeClient:
    """Serve a fixed issue tree and record each Work status write by issue."""

    tree: dict[int, tuple[str, int | None, str, str, str]] = field(
        default_factory=lambda: dict(TREE)
    )
    moves: list[tuple[int, str]] = field(default_factory=list)
    comments: list[int] = field(default_factory=list)

    def _issue(self, number: int) -> Json:
        kind, parent, state, _, _ = self.tree[number]
        parent_url = f"{API}/{parent}" if parent else None
        return {
            "node_id": f"N{number}",
            "url": f"{API}/{number}",
            "type": {"name": kind},
            "state": state,
            "parent_issue_url": parent_url,
        }

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if path == "/repos/example/demo":
            return {"visibility": "private", "full_name": "example/demo"}
        number = int(path.split("/")[5])
        if path.endswith("/comments"):
            self.comments.append(number)
        elif method == "PATCH":
            assert payload is not None
            assert payload["state"] == "closed"
            self.tree[number] = (
                *self.tree[number][:2],
                "closed",
                *self.tree[number][3:],
            )
        elif path.endswith("/sub_issues?per_page=100&page=1"):
            children = [n for n, node in self.tree.items() if node[1] == number]
            return cast("Json", cast("object", [self._issue(n) for n in children]))
        return {"id": 900, **self._issue(number)}

    def graphql(self, query: str, variables: Json) -> Json:
        if "issueFields(" in query:
            return {"data": {"organization": {"issueFields": {"nodes": [WORK_STATUS]}}}}
        if "issueFieldValues(" in query:
            _, _, _, work, ready = self.tree[cast("int", variables["number"])]
            nodes = [
                {"selected": ready, "field": {"name": "Readiness"}},
                {"selected": work, "field": {"name": "Work status"}},
            ]
            issue = {"issueFieldValues": {"nodes": nodes}}
            return {"data": {"repository": {"issue": issue}}}
        number = int(cast("str", variables["issue"])[1:])
        entry = cast("list[Json]", variables["fields"])[0]
        status = cast("str", entry["singleSelectOptionId"])
        self.moves.append((number, status))
        kind, parent, state, _, ready = self.tree[number]
        self.tree[number] = (kind, parent, state, status, ready)
        return {}


def _start_task(client: TreeClient, how: str) -> None:
    ctx = TransitionContext(client=client)
    if how == "move":
        issues.move_issue(
            issues.IssueRef("example", "demo", 4), "In progress", "R", ctx=ctx
        )
    else:
        issues.close_issue(
            issues.IssueRef("example", "demo", 4), "not-planned", client=client
        )


@uses_env
@pytest.mark.parametrize("how", ["move", "close"])
def test_starting_or_closing_a_sub_issue_rolls_up_ready_ancestors(how: str) -> None:
    client = TreeClient()
    _start_task(client, how)
    expected = [(4, "In progress")] if how == "move" else []
    assert client.moves == [*expected, (2, "In progress"), (1, "In progress")]
    assert client.comments[-2:] == [2, 1]


@uses_env
def test_other_moves_do_not_roll_up() -> None:
    client = TreeClient()
    ctx = TransitionContext(client=client)
    issues.move_issue(issues.IssueRef("example", "demo", 4), "In review", "R", ctx=ctx)
    assert client.moves == [(4, "In review")]


@uses_env
def test_repair_moves_only_ready_ancestors_of_started_work() -> None:
    client = TreeClient()
    client.tree[4] = ("Task", 3, "open", "In progress", "Ready")
    root = issues.IssueRef("example", "demo", 1)
    assert issues.repair_roll_up(root, client=client) == [
        "example/demo#2",
        "example/demo#1",
    ]
    assert client.moves == [(2, "In progress"), (1, "In progress")]
    assert issues.repair_roll_up(root, client=client) == []
    assert len(client.moves) == 2
    assert {n: client.tree[n][2:4] for n in (5, 7, 9)} == {
        5: ("open", "Todo"),
        7: ("open", "Backlog"),
        9: ("open", "Todo"),
    }


@uses_env
def test_sub_issues_follow_pages_until_a_short_page() -> None:
    size = 100  # The page size the roll-up asks for.
    full: list[Json] = [{"url": f"{API}/{n}"} for n in range(2, 2 + size)]
    pages: dict[int, list[Json]] = {1: full, 2: list[Json]()}
    paths: list[str] = []

    class Pager:
        def rest(self, _method: str, path: str) -> object:
            paths.append(path)
            return pages[int(path.rsplit("=", 1)[1])]

    ref = issues.IssueRef("example", "demo", 1)
    found = issue_roll_up.sub_issues(cast("issue_client.Client", Pager()), ref)
    assert [r.number for r in found] == list(range(2, 2 + size))
    assert len(paths) == 2
