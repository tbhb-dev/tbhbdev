import json
import re
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cli, issue_import
from tbhbdev.content.issue import link_edges
from tbhbdev.content.issue_client import Client, IssueRef

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Literal


PLAN_REF = "example/demo#1"
PLAN_MEMBER = "example/demo#4"


def run_plan(*args: str) -> int:
    return cli.main(["issue", "plan", *args])


class PlanGitHub:
    """Serve an ordered list of members and apply mutations to it."""

    def __init__(self) -> None:
        self.order = [102, 103]
        self.writes: list[str] = []
        self.lose_link_reply = False

    def rest(
        self,
        method: Literal["GET", "POST", "DELETE", "PATCH"],
        path: str,
        payload: dict[str, int] | None = None,
    ) -> list[dict[str, int]] | dict[str, object]:
        if path == "/repos/example/demo":
            return {"full_name": "example/demo", "visibility": "public"}
        number, _, tail = path.split("/issues/")[1].partition("/")
        if method == "GET":
            match number, tail:
                case "1", "sub_issues?per_page=100":
                    return [{"id": member} for member in self.order]
                case "5", "":
                    return {"id": 105, "pull_request": {}}
                case "999", "":
                    return {}
                case _:
                    kind = "Plan" if number == "1" else "Task"
                    return {"id": 100 + int(number), "type": {"name": kind}}

        assert payload is not None
        member = payload["sub_issue_id"]
        self.writes.append(method)
        match method:
            case "POST":
                assert tail == "sub_issues"
                self.order.append(member)
                if self.lose_link_reply:
                    message = "lost reply"
                    raise TimeoutError(message)
            case "DELETE":
                assert tail == "sub_issue"
                self.order.remove(member)
            case "PATCH":
                assert tail == "sub_issues/priority"
                self.order.remove(member)
                key = "before_id" if "before_id" in payload else "after_id"
                anchor = self.order.index(payload[key])
                self.order.insert(anchor + (key == "after_id"), member)
        return {}


@pytest.fixture
def plan_github(mocker: MockerFixture) -> PlanGitHub:
    github = PlanGitHub()
    api = mocker.patch("tbhbdev.issue.plan.GitHubClient", autospec=True).return_value
    api.rest.side_effect = github.rest
    return github


@pytest.mark.usefixtures("private_issue_scans")
def test_plan_writes_return_receipts_and_read_back_the_order(
    plan_github: PlanGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_plan("members", PLAN_REF) == 0
    original = json.loads(capsys.readouterr().out)
    assert original["members"] == plan_github.order == [102, 103]
    guard = original["revision"]
    changes: list[tuple[str, list[str], list[int], list[str]]] = [
        (
            "append",
            ["--rank", "1"],
            [104, 102, 103],
            ["link_sub_issue", "reorder_sub_issue"],
        ),
        ("reorder", ["--rank", "2"], [102, 104, 103], ["reorder_sub_issue"]),
        ("drop", [], [102, 103], ["unlink_sub_issue"]),
    ]
    for op, flags, expected, steps in changes:
        assert run_plan(op, PLAN_REF, PLAN_MEMBER, "--if-revision", guard, *flags) == 0
        result = json.loads(capsys.readouterr().out)
        receipt = result["receipt"]
        assert receipt["request_id"]
        assert receipt["opaque_marker"]
        assert receipt["completed_steps"] == ["resolve_member", *steps]
        assert receipt["status"] == "completed"
        assert result["members"] == plan_github.order == expected
        guard = result["revision"]
    assert run_plan("members", PLAN_REF) == 0
    assert json.loads(capsys.readouterr().out) == original


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("arguments", "code", "message"),
    [
        (["append", PLAN_REF, "invalid"], 64, "owner/repo#N"),
        (["append", PLAN_REF, "example/demo#5"], 1, "is a pull request"),
        (
            ["append", PLAN_REF, "example/demo#999"],
            1,
            "cannot read example/demo#999: no numeric issue ID",
        ),
        (["append", PLAN_REF, "example/demo#2"], 1, "already a member"),
        (["append", PLAN_REF, PLAN_MEMBER, "--rank", "4"], 1, "rank 4 is outside"),
        (["drop", PLAN_REF, "example/demo#2"], 64, "--if-revision"),
        (
            ["drop", PLAN_REF, "example/demo#2", "--if-revision", "stale"],
            1,
            "stale membership",
        ),
        (
            [
                "reorder",
                PLAN_REF,
                "example/demo#2",
                "--if-revision",
                "stale",
                "--rank",
                "2",
            ],
            1,
            "stale membership",
        ),
    ],
)
def test_plan_refuses_bad_writes(
    arguments: list[str],
    code: int,
    message: str,
    plan_github: PlanGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_plan(*arguments, "--request-id", "bad") == code
    assert message in capsys.readouterr().err
    assert plan_github.order == [102, 103]
    assert plan_github.writes == []


@pytest.mark.usefixtures("private_issue_scans")
def test_plan_append_defaults_to_the_end_and_can_preview(
    plan_github: PlanGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_plan("members", PLAN_MEMBER) == 1
    assert "must be a Plan" in capsys.readouterr().err
    argv = ["append", PLAN_REF, PLAN_MEMBER, "--request-id", "preview"]
    assert run_plan(*argv, "--dry-run") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["dry_run"] is True
    assert result["steps"] == ["resolve_member", "link_sub_issue"]
    assert "receipt" not in result
    assert plan_github.writes == []
    assert run_plan(*argv) == 0
    assert (
        json.loads(capsys.readouterr().out)["members"]
        == plan_github.order
        == [102, 103, 104]
    )


@pytest.mark.usefixtures("private_issue_scans")
def test_plan_append_resumes_after_a_lost_link_reply(
    plan_github: PlanGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    plan_github.lose_link_reply = True
    argv = [
        "append",
        PLAN_REF,
        PLAN_MEMBER,
        "--rank",
        "1",
        "--request-id",
        "retry",
    ]
    assert run_plan(*argv) == 2
    assert "request ID retry" in capsys.readouterr().err
    assert run_plan(*argv) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["members"] == plan_github.order == [104, 102, 103]
    assert result["receipt"]["request_id"] == "retry"
    assert result["receipt"]["pending_steps"] == []
    plan_github.order.append(107)
    assert run_plan(*argv) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert plan_github.writes == ["POST", "PATCH"]


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_issue_help_lists_every_dispatched_command(
    flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    expected = (
        "amend block check close comment create decision edit expire "
        "link link-sub list lint move plan refresh rehearse relations-audit render "
        "reopen show supersede transition unblock unlink-sub update view withdraw"
    )
    with pytest.raises(SystemExit) as exc:
        cli.main(["issue", flag])
    out, err = capsys.readouterr()
    assert exc.value.code == 0
    assert (err, out.startswith("usage: tbhbdev issue ")) == ("", True)
    assert all(re.search(rf"(?m)^\s+{c}\b", out) for c in expected.split(" "))
    assert not re.search(
        r"(?m)^\s+(export|ids|import|move-touches|record-audit|restore)\b", out
    )


@pytest.mark.parametrize("verb", ["link", "link-sub", "unlink-sub", "block", "unblock"])
def test_relationship_help_names_the_command(
    verb: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["issue", verb, "--help"])

    assert exc.value.code == 0
    assert capsys.readouterr().out.startswith(f"usage: tbhbdev issue {verb} ")


def test_check(tmp_path: Path) -> None:
    source = tmp_path / "issues.md"
    source.write_text(
        """### out-3/initiative.md
type: Initiative
title: Reports reach every team
criteria:
- People receive their reports
owner: example
repo: demo

### epic
type: Epic
title: Weekly report delivery
criteria:
- Weekly reports arrive on Monday
parent: out-3/initiative.md

### feature
type: Feature
labels: [tech-debt, security-debt, ]
title: Operators can schedule weekly reports
criteria:
- Operators choose a weekday
- Reports arrive that weekday
evidence: First line
Second line
parent: epic
blocked-by: epic, out-3/initiative.md

### task
type: Task
title: Add a schedule picker
verification:
- The picker shows all weekdays
parent: feature
duplicate-of: feature
""",
        encoding="utf-8",
    )
    blocks, findings = issue_import.read(source.read_text(encoding="utf-8"))
    assert findings == []
    assert issue_import.check(blocks) == []
    feature = blocks["feature"]
    assert feature.labels == ("tech-debt", "security-debt")
    assert feature.evidence == "First line\nSecond line"
    assert feature.blocked_by == ("epic", "out-3/initiative.md")
    assert blocks["task"].verification == ("The picker shows all weekdays",)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("", [("<file>", "expected issue blocks starting with ###")]),
        (
            "preamble\n###\n### a\ntype: Chore\n### a\n",
            [
                ("<file>", "expected issue blocks starting with ###"),
                ("<missing id>", "missing or repeated id"),
                ("a", "missing or repeated id"),
            ],
        ),
        ("### a\nlabels: tech-debt", [("a", "labels must be in brackets")]),
        (
            "### a\ncriteria: text",
            [("a", "criteria and verification must use list items")],
        ),
        ("### a\ntype: Task\ntype: Chore", [("a", "repeated field type")]),
        ("### a\nprose", [("a", "expected a field or a list item")]),
    ],
)
def test_read_refusals(source: str, expected: list[tuple[str, str]]) -> None:
    _, findings = issue_import.read(source)
    assert [(entry.id, entry.rule) for entry in findings] == expected


def test_check_refusals(tmp_path: Path) -> None:
    source = tmp_path / "issues.md"
    source.write_text(
        """### task
type: Task
criteria:
- Unsupported criteria
blocked-by: feature, missing, absent

### epic
type: Epic
parent: feature
duplicate-of: debt

### feature
type: Feature
parent: task
blocked-by: task
criteria:
- One criterion

### nested
type: Feature
title: Daily report delivery
parent: orphan
criteria:
- One criterion
- Another criterion

### orphan
type: Feature
title: Daily report digest
criteria:
- One criterion
- Another criterion

### debt
type: debt
parent: epic
duplicate-of: absent

### other
type: Incident
title: Reports fail every Monday
parent: absent

### loop
type: Problem
title: All report runs fail
parent: loop
duplicate-of: loop
""",
        encoding="utf-8",
    )
    blocks, findings = issue_import.read(source.read_text(encoding="utf-8"))
    findings.extend(issue_import.check(blocks))
    assert [f"Refused {finding}" for finding in findings] == [
        "Refused task: Task must have no criteria (count 1)",
        "Refused task: Task verification must be 1 to 3 (count 0)",
        "Refused task: Task requires a parent (count 0)",
        "Refused epic: criteria must be 1 to 6 (count 0)",
        "Refused epic: Epic requires a parent of type Initiative (count 1)",
        "Refused feature: criteria must be 2 to 5 (count 1)",
        "Refused feature: parent is a Task (count 1)",
        "Refused feature: Feature requires a parent of type Epic (count 1)",
        "Refused nested: Feature requires a parent of type Epic (count 1)",
        "Refused debt: unknown type (count 1)",
        "Refused other: unknown parent target (count 1)",
        "Refused loop: parent cycle (count 1)",
        "Refused task: unknown blocked-by target (count 2)",
        "Refused task: blocked-by cycle (count 1)",
        "Refused feature: blocked-by cycle (count 1)",
        "Refused debt: unknown duplicate-of target (count 1)",
        "Refused loop: duplicate-of cycle (count 1)",
    ]


@pytest.mark.parametrize(
    ("title", "warning"),
    [
        ("Bad.", True),
        ("Telecommunications infrastructure", True),
        ("Can people view reports!", True),
        ("[UI] Can people view reports?", True),
        ("Can people view reports", True),
        ("Can people view reports?", False),
    ],
)
def test_title_warning(title: str, warning: bool) -> None:
    blocks, _ = issue_import.read(f"### a\ntype: Spike\ntitle: {title}")
    assert issue_import.title_warning(blocks["a"]) is warning


@pytest.mark.parametrize(
    ("type_", "field", "minimum", "maximum"),
    [
        ("Initiative", "criteria", 1, 6),
        ("Epic", "criteria", 1, 6),
        ("Feature", "criteria", 2, 5),
        ("Defect", "criteria", 1, 3),
        ("Chore", "criteria", 1, 3),
        ("Spike", "criteria", 1, 3),
        ("Task", "verification", 1, 3),
    ],
)
def test_item_count_limits(type_: str, field: str, minimum: int, maximum: int) -> None:
    for size in (minimum - 1, minimum, maximum, maximum + 1):
        source = f"### entry\ntype: {type_}\n{field}:\n" + "- Reports arrive\n" * size
        blocks, _ = issue_import.read(source)
        counts = [
            finding.count
            for finding in issue_import.check(blocks)
            if field in finding.rule
        ]
        assert counts == ([] if minimum <= size <= maximum else [size])


def test_cycle_does_not_refuse_a_predecessor() -> None:
    edges: dict[str, tuple[str, ...]] = {"a": ("b",), "b": ("c",), "c": ("b",)}
    assert not issue_import.in_cycle("a", edges)
    assert issue_import.in_cycle("b", edges)
    assert issue_import.in_cycle("c", edges)


def refusals_for(source: str) -> list[tuple[str, str]]:
    blocks, findings = issue_import.read(source)
    findings.extend(issue_import.check(blocks))
    return [(entry.id, entry.rule) for entry in findings]


def test_blocked_by_cycle_is_refused() -> None:
    source = """### change
type: Change
blocked-by: problem

### problem
type: Problem
blocked-by: change

### decision
type: Decision
blocked-by: change
"""
    assert refusals_for(source) == [
        ("change", "blocked-by cycle"),
        ("problem", "blocked-by cycle"),
    ]


@pytest.mark.parametrize("type_", ["Change", "Problem", "Decision"])
def test_issue_blocker_is_satisfied_only_when_closed(
    type_: str, mocker: MockerFixture
) -> None:
    blocker = IssueRef("example", "demo", 7)
    client = mocker.create_autospec(Client, instance=True)
    client.rest.side_effect = [
        {"type": {"name": type_}, "state": "open"},
        {"type": {"name": type_}, "state": "closed"},
    ]

    assert link_edges.satisfied(client, blocker) is False
    assert link_edges.satisfied(client, blocker) is True
    assert client.rest.call_args_list == [mocker.call("GET", blocker.path)] * 2


@pytest.mark.parametrize("type_", ["Change", "Problem", "Decision"])
def test_parent_of_the_wrong_type_is_refused(type_: str) -> None:
    source = f"""### child
type: {type_}
parent: work

### work
type: Task
parent: child
verification:
- The picker shows all weekdays
"""
    assert ("child", "parent is a Task") in refusals_for(source)


def finding(code: str, path: str) -> SimpleNamespace:
    return SimpleNamespace(code=code, path=path, message=f"{code} message")


def fake_lint(
    mocker: MockerFixture,
    refusals: tuple[object, ...] = (),
    warnings: tuple[object, ...] = (),
) -> list[tuple[str, str, object, object, bool]]:
    calls: list[tuple[str, str, object, object, bool]] = []

    def lint(
        body: str,
        kind: str,
        schemas: object,
        *,
        metadata: object = None,
        check_metadata: bool = True,
    ) -> SimpleNamespace:
        calls.append((body, kind, schemas, metadata, check_metadata))
        return SimpleNamespace(refusals=refusals, warnings=warnings)

    mocker.patch("tbhbdev.content.vet.lint", autospec=True, side_effect=lint)
    return calls


def test_lint_reports_findings_by_severity(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    draft = tmp_path / "draft.md"
    draft.write_text("# Title\n", encoding="utf-8")
    calls = fake_lint(
        mocker,
        (finding("cue", "blocks.outcome.metrics"),),
        (finding("task-title", "blocks.title.visible"),),
    )
    assert cli.main(["issue", "lint", str(draft), "--type", "task"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "schema: version 1",
        "error cue [outcome] cue message",
        "warning task-title [title] task-title message",
        "1 errors, 1 warnings.",
    ]
    assert calls[0][:2] == ("# Title\n", "task")


def test_lint_passes_with_warnings_only(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_lint(mocker, (), (finding("joined-checks", "blocks.verification"),))
    mocker.patch.object(sys.stdin, "read", autospec=True, return_value="# Title\n")
    assert cli.main(["issue", "lint", "-", "--type", "feature"]) == 0
    assert "warning joined-checks [verification]" in capsys.readouterr().out


def test_lint_records_the_selected_schemas(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_lint(mocker)
    mocker.patch.object(sys.stdin, "read", autospec=True, return_value="# Title\n")
    argv = ["issue", "lint", "-", "--type", "chore", "--schemas", str(tmp_path)]
    assert cli.main(argv) == 0
    assert capsys.readouterr().out.startswith(f"schema: {tmp_path}\n")
    assert calls[0][2] == tmp_path


def test_lint_strips_a_trailer_only_draft(mocker: MockerFixture) -> None:
    calls = fake_lint(mocker)
    draft = "Generated-by: LLM harness=example\n"
    mocker.patch.object(sys.stdin, "read", autospec=True, return_value=draft)

    assert cli.main(["issue", "lint", "-", "--type", "chore"]) == 0
    assert calls[0][0] == ""


@pytest.mark.parametrize(
    ("body", "prose"),
    [
        ("Body", "Body"),
        ("Body\n\nGenerated-by: LLM harness=example;model=example\n", "Body"),
        ("Body\r\n\r\nAssisted-by: LLM harness=example\r\n", "Body"),
        (
            (
                "Body\n\nGenerated-by: LLM harness=example\n"
                "\nAssisted-by: LLM harness=example\n"
            ),
            "Body",
        ),
        (
            "```text\nGenerated-by: LLM harness=example\n```",
            "```text\nGenerated-by: LLM harness=example\n```",
        ),
    ],
    ids=["plain", "footer", "crlf-footer", "repeated-footer", "code"],
)
def test_lint_reads_a_reference_without_the_vault(
    body: str,
    prose: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            assert (method, path) == ("GET", "/repos/o/r/issues/7")
            return {
                "title": "Readers can retry",
                "body": body,
                "type": {"name": "Feature"},
            }

    calls = fake_lint(mocker)
    mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True, side_effect=Client
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["issue", "lint", "o/r#7"]) == 0
    assert calls[0][:2] == (f"# Readers can retry\n\n{prose}", "feature")


def test_lint_checks_metadata_only_on_the_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    body = "---\nrelates_to:\n  - o/r#3\n---\n\n## Plan\n\nShip it."

    class Client:
        def rest(self, *_: object) -> dict[str, object]:
            return {"title": "Ship it", "body": body, "type": {"name": "Plan"}}

    calls = fake_lint(mocker)
    mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True, side_effect=Client
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["issue", "lint", "o/r#7"]) == 0
    assert calls[0][3:] == ({"relates_to": ["o/r#3"]}, False)
    draft = tmp_path / "draft.md"
    draft.write_text(body, encoding="utf-8")
    assert cli.main(["issue", "lint", str(draft), "--type", "plan"]) == 0
    assert calls[1][3:] == ({"relates_to": ["o/r#3"]}, True)


def test_lint_checks_a_filed_issue_under_its_current_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    body = "# Retired heading\n\nShip it."

    class Client:
        def rest(self, *_: object) -> dict[str, object]:
            return {"title": "Ship it", "body": body, "type": {"name": "Chore"}}

    calls = fake_lint(mocker)
    mocker.patch(
        "tbhbdev.issue.command.GitHubClient", autospec=True, side_effect=Client
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["issue", "lint", "o/r#7"]) == 0
    assert calls[0][0] == "# Ship it\n\nShip it."


def test_lint_needs_a_type_and_a_readable_source(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_lint(mocker)
    draft = tmp_path / "draft.md"
    draft.write_text("# Title\n", encoding="utf-8")
    assert cli.main(["issue", "lint", str(draft)]) == 2
    assert cli.main(["issue", "lint", str(tmp_path / "absent.md")]) == 2
    assert calls == []
    assert capsys.readouterr().err.splitlines() == [
        "tbhbdev issue: give --type for this source",
        (
            "tbhbdev issue: cannot read the issue text: [Errno 2] "
            f"No such file or directory: '{tmp_path / 'absent.md'}'"
        ),
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("---\n[1]\n---\n# T\n", "Frontmatter must be a mapping."),
        ("---\ntype: Task\n", "unterminated frontmatter"),
    ],
)
def test_lint_refuses_unreadable_frontmatter(
    text: str,
    message: str,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = fake_lint(mocker)
    mocker.patch.object(sys.stdin, "read", autospec=True, return_value=text)
    assert cli.main(["issue", "lint", "-", "--type", "task"]) == 1
    assert calls == []
    assert f"error draft [draft] {message}" in capsys.readouterr().out


def _write_issue_store(path: Path, *, allow_offline: bool = True) -> dict[str, object]:
    payload: dict[str, object] = {
        "allow_offline": allow_offline,
        "issues": [
            {
                "id": "1",
                "title": "Open issue",
                "state": "open",
                "version": 1,
                "comments": [],
            },
            {
                "id": "2",
                "title": "Closed issue",
                "state": "closed",
                "version": 2,
                "comments": [],
            },
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


@pytest.mark.parametrize(
    "case",
    [
        (
            "list",
            "good",
            ["list", "--json", "--offline", "--limit", "1", "--cursor", "0"],
            0,
        ),
        ("list", "good", ["list"], 0),
        ("list", "good", ["list", "--cursor", "2"], 0),
        ("list", "rejected", ["list", "--offline"], 1),
        ("list", "unavailable", ["list", "--snapshot"], 2),
        ("list", "invalid store", ["list"], 2),
        ("list", "malformed", ["list", "--limit", "0"], 64),
        ("list", "malformed", ["list", "--cursor", "bad"], 64),
        (
            "show",
            "good",
            ["show", "1", "--json", "--snapshot", "--limit", "1", "--cursor", "0"],
            0,
        ),
        ("show", "good", ["show", "1"], 0),
        ("show", "rejected", ["show", "999", "--snapshot"], 1),
        ("show", "unavailable", ["show", "1", "--fresh"], 2),
        ("show", "malformed", ["show", "1", "--offline", "--fresh"], 64),
        ("update", "malformed", ["update", "1", "--if-version", "0"], 64),
        ("update", "malformed", ["update", "1", "--request-id", "req-4"], 64),
        ("comment", "malformed", ["comment", "1"], 64),
        ("reopen", "malformed", ["reopen", "2", "--request-id", ""], 64),
    ],
)
def test_new_issue_verbs_exit_and_stream_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, list[str], int],
) -> None:
    verb, kind, argv, expected_code = case
    store = tmp_path / "issues.json"
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))
    if kind == "invalid store":
        store.write_text("{}", encoding="utf-8")
    elif kind != "unavailable" or verb == "show":
        _write_issue_store(store, allow_offline=(kind != "rejected" or verb != "list"))

    code = cli.main(["issue", *argv])
    captured = capsys.readouterr()
    assert code == expected_code
    if expected_code == 0:
        assert captured.out.strip() != ""
        assert captured.err == ""
    else:
        assert captured.out == ""
        assert captured.err.strip() != ""


def test_read_without_a_store_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TBHBDEV_ISSUE_STORE", raising=False)

    assert cli.main(["issue", "list"]) == 64
    assert "set TBHBDEV_ISSUE_STORE" in capsys.readouterr().err


def test_read_pagination_and_json_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = tmp_path / "issues.json"
    _write_issue_store(store)
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))

    argv = ["issue", "list", "--json", "--snapshot", "--limit", "1", "--cursor", "1"]
    assert cli.main(argv) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    data = json.loads(captured.out)
    assert [item["id"] for item in data["issues"]] == ["2"]


@pytest.mark.parametrize(
    "argv",
    [
        ["issue"],
        *(
            ["issue", verb]
            for verb in (
                "import",
                "record-audit",
                "ids",
                "move-touches",
                "export",
                "restore",
            )
        ),
    ],
)
def test_existing_issue_usage_keeps_prior_exit_code(
    capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2
    assert capsys.readouterr().out == ""


def test_work_note_needs_a_qualified_reference(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        cli.main(["issue", "comment", "7", "--body", "Note", "--kind", "update"]) == 64
    )
    assert "GitHub writes require owner/repo#N" in capsys.readouterr().err


def test_work_note_resolves_a_hash_reference_against_repo(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    add = mocker.patch(
        "tbhbdev.issue.command.content.add_comment", autospec=True, return_value={}
    )
    argv = ["issue", "comment", "#7", "--repo", "example/repo", "--body", "Note"]
    assert cli.main(argv) == 0
    assert add.call_args.args[0].issue_id == "example/repo#7"
    assert capsys.readouterr().out == "{}\n"


def test_work_note_refuses_a_hash_reference_without_repo(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["issue", "comment", "#7", "--body", "Note"]) == 64
    assert "GitHub writes require owner/repo#N" in capsys.readouterr().err


@pytest.mark.parametrize("ref", ["7", "#0", "#-7", "#²", "bad#7", "example/..#7"])
def test_issue_relationship_rejects_bad_refs(
    ref: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["issue", "link-sub", ref, "#9"])
    assert exc.value.code == 2
    assert capsys.readouterr().err.endswith(": expected owner/repo#N or #N\n")


@pytest.mark.parametrize("direction", [(), ("--by", "#9", "--blocking", "#8")])
def test_issue_relationship_requires_one_direction(
    direction: tuple[str, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["issue", "block", "#7", *direction])
    assert exc.value.code == 2
    assert "--blocking" in capsys.readouterr().err
