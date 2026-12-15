"""Tests for the `tbhbdev` command's dispatch to its tools."""

import json
import subprocess
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev import cli, secret, telemetry
from tbhbdev.content import issue_client, issues
from tbhbdev.content.issue import roll_up as issue_roll_up
from tbhbdev.content.issues import TransitionContext
from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from pytest_mock import MockerFixture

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


def test_secret_command_is_registered() -> None:
    assert cli.TOOLS["secret"] is secret.main


@pytest.mark.parametrize("name", ["nope", "unknown-tool", "agy"])
def test_unknown_tool_fails_with_usage(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([name, "x"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"tbhbdev: unknown tool {name!r}\n{USAGE}"


def test_removed_analytics_command_fails_with_root_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert "  analytics\n" not in USAGE
    assert cli.main(["analytics"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"tbhbdev: unknown tool 'analytics'\n{USAGE}"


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


@pytest.mark.parametrize(
    "name",
    ["adr", "bazel", "escalate", "guard-sendmessage-clock", "guard-ops-no-lazy-stop"],
)
def test_a_removed_command_is_an_unknown_tool(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([name]) == 2
    assert f"unknown tool {name!r}" in capsys.readouterr().err


def test_secret_is_a_tool() -> None:
    assert "secret" in cli.TOOLS


def test_bazel_wrapper_is_a_tool() -> None:
    assert "bazel-wrapper" in cli.TOOLS


def test_identity_trailer_does_not_import_unrelated_modules(tmp_path: Path) -> None:
    forbidden = (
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
        "tbhbdev.agent.run_host.agy",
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


def test_main_sends_a_call_line_before_the_tool_runs(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    events: list[str] = []

    def call_line(argv: Sequence[str]) -> None:
        events.append(f"line {list(argv)}")

    mocker.patch.object(telemetry, "call_line", autospec=True, side_effect=call_line)
    monkeypatch.setitem(
        cli.TOOLS, "fake", lambda _argv, _prog: events.append("tool") or 0
    )

    assert cli.main(["fake", "arg"]) == 0
    assert cli.main(["fake", "arg"]) == 0
    assert events == ["line ['fake', 'arg']", "tool"] * 2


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


def test_github_writes_require_a_qualified_ref(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    client = mocker.patch("tbhbdev.issue.command.GitHubClient", autospec=True)
    assert cli.main(["issue", "reopen", "2"]) == 64
    assert "GitHub writes require owner/repo#N" in capsys.readouterr().err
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


def test_github_close_dry_run_validates_without_patching(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True
    ).return_value
    client.rest.return_value = {"state": "open"}
    close_issue = mocker.patch(
        "tbhbdev.issue.command.content.close_issue", autospec=True
    )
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


@pytest.mark.parametrize("read_state", ["open", "closed"])
def test_reopen_writes_to_github(
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    read_state: str,
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    client = mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True
    ).return_value
    current = {"state": "closed", "node_id": "I2"}
    client.rest.side_effect = [
        current,
        current | {"state": "open"},
        current | {"state": read_state},
    ]
    mocker.patch("tbhbdev.content.issue_client.audit", autospec=True)
    plan = mocker.patch(
        "tbhbdev.issue.command.native_status.plan_status", autospec=True
    )
    apply = mocker.patch(
        "tbhbdev.issue.command.native_status.apply_status", autospec=True
    )
    opened = read_state == "open"
    assert cli.main(["issue", "reopen", "example/demo#2"]) == (0 if opened else 2)
    assert client.rest.call_args_list[-2:] == [
        mocker.call("PATCH", "/repos/example/demo/issues/2", {"state": "open"}),
        mocker.call("GET", "/repos/example/demo/issues/2"),
    ]
    assert apply.call_count == plan.call_count == int(opened)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (
            ["update", "--state", "closed", "--if-version", "1"],
            "version mismatch: expected 1, got 2",
        ),
        (["reopen"], "issue example/demo#2 is already open"),
    ],
)
def test_github_write_refusals_do_not_write(
    args: list[str],
    message: str,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True
    ).return_value
    client.rest.return_value = {"state": "open", "version": 2}
    audit = mocker.patch("tbhbdev.content.issue_client.audit", autospec=True)

    assert cli.main(["issue", args[0], "example/demo#2", *args[1:]]) == 1
    assert capsys.readouterr() == ("", f"tbhbdev issue: {message}\n")
    client.rest.assert_called_once_with("GET", "/repos/example/demo/issues/2")
    client.graphql.assert_not_called()
    audit.assert_not_called()


@pytest.mark.parametrize("refused", [False, True])
def test_github_title_update_scans_after_clean_vale_result(
    refused: bool,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    client = mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True
    ).return_value
    title = "Readers can retry reports"
    current = {"title": "Old title", "state": "open", "version": 2}
    updated = current | {"title": title}
    client.rest.side_effect = [
        current,
        {"full_name": "example/demo", "visibility": "public"},
        updated,
    ]
    lint = mocker.patch(
        "tbhbdev.issue.title.pr_prose.lint", autospec=True, return_value=[]
    )
    scan = mocker.patch(
        "tbhbdev.issue.title.content.check_text",
        autospec=True,
        side_effect=issues.Refused("unsafe title") if refused else None,
    )
    audit = mocker.patch("tbhbdev.content.issue_client.audit", autospec=True)

    command = ["issue", "update", "example/demo#2", "--title", title]
    assert cli.main([*command, "--if-version", "2"]) == int(refused)
    lint.assert_called_once_with([title], 1, vale_only=True)
    scan.assert_called_once()
    api, text, source, visibility = scan.call_args.args
    assert (api, text, source, visibility) == (client, title, "issue title", "PUBLIC")
    assert scan.call_args.kwargs == {"repo": "example/demo"}
    reads = [
        mocker.call("GET", "/repos/example/demo/issues/2"),
        mocker.call("GET", "/repos/example/demo"),
    ]
    captured = capsys.readouterr()
    if refused:
        assert captured == ("", "tbhbdev issue: unsafe title\n")
        assert client.rest.call_args_list == reads
        audit.assert_not_called()
    else:
        assert captured.err == ""
        result = json.loads(captured.out)
        assert result.pop("receipt")["status"] == "completed"
        assert result == {"dry_run": False, "issue": updated}
        assert client.rest.call_args_list == [
            *reads,
            mocker.call("PATCH", "/repos/example/demo/issues/2", {"title": title}),
        ]
        audit.assert_called_once()
    client.graphql.assert_not_called()


def test_github_title_update_refuses_a_vale_error_before_any_request(
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    client = mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True
    ).return_value
    lint = mocker.patch(
        "tbhbdev.issue.title.pr_prose.lint",
        autospec=True,
        return_value=[(1, "vale Vale.Avoid: do not use this")],
    )

    command = ["issue", "update", "example/demo#2", "--title", "Bad title"]
    assert cli.main(command) == 1
    assert "vale Vale.Avoid: do not use this" in capsys.readouterr().err
    assert lint.call_args.args[0] == ["Bad title"]
    client.rest.assert_not_called()


def test_github_title_update_refuses_when_vale_cannot_run(
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    client = mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True
    ).return_value
    mocker.patch(
        "tbhbdev.issue.title.pr_prose.lint",
        autospec=True,
        side_effect=SystemExit("no vale"),
    )

    command = ["issue", "update", "example/demo#2", "--title", "Fine title"]
    assert cli.main(command) == 1
    assert "cannot lint the issue title: no vale" in capsys.readouterr().err
    client.rest.assert_not_called()


uses_env = pytest.mark.usefixtures("private_issue_scans")

PLANNING_STATUSES: list[Json] = [
    {"id": f"PS_{name}", "name": name} for name in (*issues.OPEN_WORK_STATUSES, "Done")
]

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
        if "planningStatuses(" in query:
            nodes = {"nodes": PLANNING_STATUSES}
            return {"data": {"organization": {"planningStatuses": nodes}}}
        if "issueFieldValues(" in query:
            ready = self.tree[cast("int", variables["number"])][4]
            nodes = [{"selected": ready, "field": {"name": "Readiness"}}]
            issue = {"issueFieldValues": {"nodes": nodes}}
            return {"data": {"repository": {"issue": issue}}}
        if "projectItems(" in query:
            work = self.tree[int(cast("str", variables["issue"])[1:])][3]
            item = {
                "project": {"title": "Work", "owner": {"login": "example"}},
                "fieldValueByName": {"name": work},
            }
            return {"data": {"node": {"projectItems": {"nodes": [item]}}}}
        if "setIssueStatus(" not in query:
            work = self.tree[cast("int", variables["number"])][3]
            issue = {"status": {"id": f"PS_{work}", "name": work}}
            return {"data": {"repository": {"issue": issue}}}
        number = int(cast("str", variables["issue"])[1:])
        status = cast("str", variables["status"]).removeprefix("PS_")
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
    expected = [(4, "In progress" if how == "move" else "Done")]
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
