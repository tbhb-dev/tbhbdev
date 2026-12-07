import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, call

import pytest

from tbhbdev import cli, issue_status
from tbhbdev.content import issue_client, issue_pickup, issues
from tbhbdev.content import issue_link_checks as checks
from tbhbdev.content_model import Json, Refused

LEGACY_NOTES = (
    issue_status.LegacyNote("open", "Feature", "Open"),
    issue_status.LegacyNote("unverified", "Chore", "Unverified"),
    issue_status.LegacyNote("verified-gap", "Feature", "Verified"),
    issue_status.LegacyNote("verified-ready", "Feature", "Verified", ready=True),
    issue_status.LegacyNote("done-merged", "Feature", "Done", merged_pr=True),
    issue_status.LegacyNote("done-bare", "Feature", "Done"),
    issue_status.LegacyNote("proposal", "Decision", "Proposed"),
)


def test_legacy_status_mapping_and_receipt() -> None:
    mapped, receipt = issue_status.map_statuses(LEGACY_NOTES)

    assert {m.id: m.work_status for m in mapped} == {
        "open": "Draft",
        "unverified": "Draft",
        "verified-gap": "Draft",
        "verified-ready": "Ready",
        "done-merged": "Merged",
        "done-bare": "Draft",
        "proposal": "Draft",
    }
    assert all(m.reason for m in mapped)
    assert receipt == {
        "open": "Open",
        "unverified": "Unverified",
        "verified-gap": "Verified",
        "verified-ready": "Verified",
        "done-merged": "Done",
        "done-bare": "Done",
        "proposal": "Proposed",
    }


def test_decision_check_lists_proposed() -> None:
    assert issue_status.proposed_decisions(LEGACY_NOTES) == ["proposal"]


def test_unverified_defect_is_not_mapped() -> None:
    note = issue_status.LegacyNote("bug", "Defect", "Unverified")

    with pytest.raises(ValueError, match="Unverified Defect"):
        issue_status.map_statuses([note])


@pytest.mark.parametrize(
    ("merged", "pr_refusal"),
    [(True, ""), (False, "unmerged PR"), (None, "missing access to PR")],
)
def test_replay_plan_order(
    merged: bool | None,
    pr_refusal: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run = {"issue": "old-run", "plan": "p", "active": True, "touches": ["running"]}
    context = {
        "id_map": {"first": "a", "old-run": "run"},
        "plans": [
            {"id": plan, "active": n > 0, "priority": rank, "slots": n, "issues": ids}
            for rank, (plan, n, ids) in enumerate(
                [("p", 2, ["first", "b"]), ("q", 1, ["c", "first"]), ("idle", 0, [])],
                1,
            )
        ],
        "watcher_history": [run],
    }
    plan = tmp_path / "plans.json"
    original = json.dumps(context)
    plan.write_text(original, encoding="utf-8")
    rows = [
        {
            "address": f"example/demo#{number}",
            "repo": "example/demo",
            "body": f"Touches: {issue_id}",
            "fields": {"ID": issue_id, "Readiness": "Ready", "Work status": "Todo"}
            | ({"needs": ["example/demo#10"]} if issue_id == "a" else {})
            | ({"Priority": "Expedite"} if issue_id in {"run", "free"} else {}),
            "state": "closed" if issue_id == "done" else "open",
            "graph": {
                "parent": "example/demo#4" if issue_id == "c" else None,
                "blocked_by": ["example/demo#5"] if issue_id == "a" else [],
            },
        }
        for number, issue_id in enumerate(("a", "b", "c", "run", "done", "free"), 1)
    ]
    snapshot = SimpleNamespace(rows={"issue": rows}, age_seconds=10)
    store = Mock(run_snapshot=Mock(return_value=snapshot))
    monkeypatch.setattr(issue_pickup, "IssueSnapshotStore", Mock(return_value=store))
    lookup = Mock(return_value=merged, side_effect=OSError if merged is None else None)
    monkeypatch.setattr(issue_pickup, "satisfied", lookup)
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    args = ["issue", "pickup", str(plan), "--repo", "example/demo", "--snapshot"]

    def report(status: int = 0, *options: str) -> dict[str, Any]:
        assert cli.main([*args, *options]) == status
        return json.loads(capsys.readouterr().out)

    result = report()
    assert result["selected"] == ["a" if merged else "b", "c", "free"]
    by_id = {row["id"]: row for row in result["issues"]}
    assert by_id["a"]["memberships"] == [
        {"plan": "p", "rank": 1},
        {"plan": "q", "rank": 2},
    ]
    assert by_id["b" if merged else "a"]["reasons"] == (
        ["plan p has no slots"]
        if merged
        else [f"{pr_refusal} example/demo#10", "plan q has no slots"]
    )
    assert by_id["run"]["reasons"] == ["issue already active"]

    assert [row["id"] for row in report(0, "--blocker", "done")["issues"]] == ["a"]
    filtered = report(0, "--plan", "q", "--parent", "run")
    assert [row["id"] for row in filtered["issues"]] == ["c"]
    assert plan.read_text(encoding="utf-8") == original

    rows.append(rows[0])
    assert report(2)["problems"] == [
        "incomplete pickup input: duplicate issue ID a in snapshot"
    ]
    rows.pop()

    candidate = rows[0]
    fields = cast("Json", candidate["fields"])
    fields.pop("needs")
    journal = Mock(pending_steps={"example/demo#6": ("edit",)}.get)
    monkeypatch.setattr(issue_pickup, "IssueJournal", Mock(return_value=journal))

    def refusals() -> list[str]:
        return cast("list[str]", report()["issues"][0]["reasons"])

    for parent, blockers, reason in (
        ("first", [], "ancestor cycle at a"),
        ("unknown", [], "missing access to ancestor unknown"),
        ("done", [], "ancestor done is closed"),
        ("free", [], "pending writes for free"),
        (None, ["free"], "pending writes for free"),
        (None, ["run"], "open blocker run"),
        (None, ["unknown"], "missing access to blocker unknown"),
    ):
        candidate["graph"] = {"parent": parent, "blocked_by": blockers}
        assert refusals()[0] == reason

    candidate["graph"] = {"parent": None, "blocked_by": []}
    candidate["body"] = ""
    assert refusals()[0] == "missing or invalid Touches"
    candidate["body"] = "Touches: running/file"
    assert refusals()[0] == "path claim held by run"
    candidate["graph"] = {"parent": None, "blocked_by": ["run"]}
    fields.update(stack_on="run", stack_reason="follow-up")
    assert refusals()[0] == "stack on run is not permitted"
    run["allow_stack"] = True
    plan.write_text(json.dumps(context), encoding="utf-8")
    assert not refusals()
    snapshot.age_seconds = 301
    result = report(2)
    assert (result["selected"], result["problems"]) == ([], ["stale issue snapshot"])


def test_check_maps_legacy_statuses_and_emits_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "legacy.md"
    source.write_text(
        """### init
type: Initiative
title: Reports reach every team
criteria:
- People receive their reports
status: Open

### epic
type: Epic
title: Weekly report delivery
criteria:
- Weekly reports arrive on Monday
parent: init
status: Verified

### feat-ready
type: Feature
title: Operators can schedule weekly reports
criteria:
- Operators choose a weekday
- Reports arrive that weekday
parent: epic
status: Verified
ready: true

### feat-merged
type: Feature
title: Teams can export weekly reports
criteria:
- Teams select export format
- Reports export cleanly
parent: epic
status: Done
merged-pr: true

### feat-done-bare
type: Feature
title: Teams can archive weekly reports
criteria:
- Teams select archive action
- Reports move to archive
parent: epic
status: Done

### chore-unverified
type: Chore
title: Clean up stale report drafts
criteria:
- Stale drafts are removed
status: Unverified

### proposal
type: Decision
title: Adopt weekly report schedule
status: Proposed
""",
        encoding="utf-8",
    )
    entries = set(tmp_path.iterdir())
    assert cli.main(["issue", "import", str(source), "--check"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["checked"] == 7
    mappings = {entry["id"]: entry for entry in report["mappings"]}
    assert {k: v["work_status"] for k, v in mappings.items()} == {
        "init": "Draft",
        "epic": "Draft",
        "feat-ready": "Ready",
        "feat-merged": "Merged",
        "feat-done-bare": "Draft",
        "chore-unverified": "Draft",
        "proposal": "Draft",
    }
    assert all(v["reason"] for v in mappings.values())
    assert report["receipt"] == {
        "init": "Open",
        "epic": "Verified",
        "feat-ready": "Verified",
        "feat-merged": "Done",
        "feat-done-bare": "Done",
        "chore-unverified": "Unverified",
        "proposal": "Proposed",
    }
    assert report["proposed_decisions"] == ["proposal"]
    assert set(tmp_path.iterdir()) == entries


def test_check_mixed_status_and_status_free_blocks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "mixed.md"
    source.write_text(
        """### init
type: Initiative
title: Reports reach every team
criteria:
- People receive their reports

### epic
type: Epic
title: Weekly report delivery
criteria:
- Weekly reports arrive on Monday
parent: init
status: Verified
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(source), "--check"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["checked"] == 2
    assert len(report["mappings"]) == 1
    assert report["mappings"][0]["id"] == "epic"
    assert report["mappings"][0]["work_status"] == "Draft"
    assert report["mappings"][0]["reason"]
    assert report["receipt"] == {"epic": "Verified"}
    assert report["proposed_decisions"] == []


def test_check_refuses_unverified_defect_and_malformed_booleans(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    defect_file = tmp_path / "defect.md"
    defect_file.write_text(
        """### bug
type: Defect
title: Reports fail when exported on Monday
criteria:
- Export succeeds on Monday
status: Unverified
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(defect_file), "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Refused bug:" in captured.err
    assert "Unverified Defect" in captured.err

    bool_file = tmp_path / "bad_bool.md"
    bool_file.write_text(
        """### feat
type: Chore
title: Clean up stale report drafts
criteria:
- Stale drafts are removed
status: Verified
ready: yes

### other
type: Chore
title: Archive old report drafts
criteria:
- Old drafts are archived
status: Done
merged-pr: 1
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(bool_file), "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Refused feat: ready must be true or false" in captured.err
    assert "Refused other: merged-pr must be true or false" in captured.err


def test_live_issue_reads(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = Path(__file__).with_name("testdata") / "issue_reads.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    replies: dict[str, dict[str, object]] = fixture["replies"]
    cases: list[
        tuple[list[str], str, int, object, str, list[tuple[str, str, object]]]
    ] = fixture["cases"]

    def graphql(_client: object, query: str, variables: object) -> dict[str, object]:
        field, reply, expected = next(responses)
        assert field in query
        assert expected is None or variables == expected
        if reply == "unavailable":
            raise OSError
        return replies[reply]

    monkeypatch.setattr("tbhbdev.content.issue_client.GitHubClient.graphql", graphql)
    for argv, repo, status, stdout, stderr, requests in cases:

        def gh(_argv: list[str], repo: str = repo) -> SimpleNamespace:
            return SimpleNamespace(returncode=0, stdout=repo)

        monkeypatch.setattr("tbhbdev.pull_request.close.gh", gh)
        responses = iter(requests)
        assert cli.main(["issue", *argv]) == status, argv
        output = capsys.readouterr()
        actual = json.loads(output.out) if isinstance(stdout, dict) else output.out
        assert (actual, output.err) == (stdout, stderr), argv
        assert next(responses, None) is None, argv


_CREATE_REPO = "tbhb-dev/tbhbdev"
_CREATE_REQUEST = "12345678-1234-4234-8234-123456789abc"
_CREATE_CLIENT = "tbhbdev.pull_request.issue_creation.GitHubClient"


@pytest.fixture
def create_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.delenv("TBHBDEV_RUN_LOG", raising=False)
    monkeypatch.delenv("TBHBDEV_RUN_STAMP_DIR", raising=False)
    body = tmp_path / "body.md"
    body.write_text("criteria:\n- Reports reach readers\n", encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_WRITER", "github")
    monkeypatch.setattr("tbhbdev.content.issues._scan", Mock())
    return [
        "issue",
        "create",
        f"--repo={_CREATE_REPO}",
        "--type=Chore",
        "--title=Send reports to readers",
        "--body-file",
        str(body),
        "--label=reports",
        "--label=delivery",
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

    monkeypatch.setattr(_CREATE_CLIENT, Mock(return_value=Mock(rest=rest)))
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
    mutation = dict[str, object]()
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


def test_create_task_links_parent_and_blocker_and_prints_issue(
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
    block = Mock()
    monkeypatch.setattr("tbhbdev.content.issues.link_dependency", block)
    assert (
        cli.main(
            [
                *create_args,
                "--type",
                "Task",
                "--parent",
                "#3",
                "--blocked-by",
                "example/demo#5",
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
    block.assert_called_once()
    assert [ref.issue_id for ref in block.call_args.args] == [
        f"{_CREATE_REPO}#7",
        "example/demo#5",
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


LINK_ISSUE = "/repos/example/demo/issues/7"
LINK_TARGET = "/repos/example/other/issues/9"


@pytest.fixture
def link_api(monkeypatch: pytest.MonkeyPatch) -> Mock:
    replies: dict[str, object] = {
        LINK_ISSUE: {"id": 456, "node_id": "DUP"},
        LINK_TARGET: {"id": 123, "node_id": "CANONICAL", "url": LINK_TARGET},
        f"{LINK_TARGET}/dependencies/blocked_by?per_page=100": list[object](),
        "/repos/example/demo": {"full_name": "example/demo", "visibility": "public"},
        "/repos/example/other": {"full_name": "example/other", "visibility": "public"},
    }

    def rest(method: str, path: str, *_payload: object) -> object:
        return replies[path] if method == "GET" else dict[str, object]()

    api = Mock()
    api.rest.side_effect = rest
    monkeypatch.setattr(issues, "GitHubClient", lambda: api)
    monkeypatch.setattr("tbhbdev.content.issues._audit", Mock())
    monkeypatch.setattr("tbhbdev.content.issue_relationships.audit", Mock())
    return api


@pytest.mark.parametrize(
    ("flag", "directions", "write"),
    [
        (
            "--parent",
            ("parent", "sub_issue"),
            call("POST", f"{LINK_TARGET}/sub_issues", {"sub_issue_id": 456}),
        ),
        (
            "--blocked-by",
            ("blocked_by", "blocks"),
            call("POST", f"{LINK_ISSUE}/dependencies/blocked_by", {"issue_id": 123}),
        ),
    ],
)
def test_link_reports_the_written_edge(
    flag: str,
    directions: tuple[str, str],
    write: object,
    link_api: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["issue", "link", "example/demo#7", flag, "example/other#9"]) == 0
    assert link_api.rest.call_args == write
    forward, reverse = directions
    assert json.loads(capsys.readouterr().out) == {
        "issue": "example/demo#7",
        "target": "example/other#9",
        "forward": forward,
        "reverse": reverse,
    }


@pytest.mark.parametrize("remove", [False, True])
def test_link_duplicate_reports_the_written_edge(
    remove: bool, link_api: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    link_api.graphql.return_value = {
        "data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": "OPEN"}}}
    }
    argv = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
    assert cli.main([*argv, *(["--remove"] if remove else [])]) == 0
    query, variables = cast(
        "tuple[str, dict[str, dict[str, str]]]", link_api.graphql.call_args.args
    )
    if remove:
        assert "unmarkIssueAsDuplicate" in query
        assert variables == {
            "input": {"duplicateId": "DUP", "canonicalId": "CANONICAL"}
        }
    else:
        assert "closeIssue" in query
        assert variables == {
            "input": {
                "issueId": "DUP",
                "duplicateIssueId": "CANONICAL",
                "stateReason": "DUPLICATE",
            }
        }
    assert json.loads(capsys.readouterr().out) == {
        "issue": "example/demo#7",
        "target": "example/other#9",
        "forward": "duplicate_of",
        "reverse": "duplicates",
    }


def test_issue_unblock_accepts_githubs_empty_delete_response(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        method, path = argv[-2:]
        if method == "GET":
            assert path == LINK_TARGET
            return subprocess.CompletedProcess(argv, 0, stdout='{"id":123}')
        assert (method, path) == ("DELETE", f"{LINK_ISSUE}/dependencies/blocked_by/123")
        return subprocess.CompletedProcess(argv, 0, stdout="")

    monkeypatch.setattr("tbhbdev.content.issue_relationships.audit", Mock())
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GH_TOKEN", "test-token")
    monkeypatch.setattr(subprocess, "run", run)
    assert (
        cli.main(["issue", "unblock", "example/demo#7", "--by", "example/other#9"]) == 0
    )
    assert capsys.readouterr() == ("", "")


def test_link_duplicate_dry_run_does_not_write(
    link_api: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    audit = Mock()
    monkeypatch.setattr("tbhbdev.content.issues._audit", audit)
    argv = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
    assert cli.main([*argv, "--dry-run"]) == 0
    link_api.graphql.assert_not_called()
    audit.assert_not_called()


PARENT = issue_client.IssueRef("example", "demo", 1)
CHILD = issue_client.IssueRef("example", "demo", 2)
PRIVATE = issue_client.IssueRef("example", "secret", 3)


@dataclass
class LinkFake:
    """Serve canned GitHub reads; a missing path is unreadable."""

    pages: dict[str, object] = field(default_factory=dict)

    def put(
        self,
        ref: issue_client.IssueRef,
        kind: str = "Task",
        parent: issue_client.IssueRef | None = None,
        children: int = 0,
    ) -> None:
        self.pages[ref.path] = {
            "id": 1000 + ref.number,
            "url": f"https://api.github.com{ref.path}",
            "type": {"name": kind},
            "updated_at": "v1",
            "sub_issues_summary": {"total": children},
            "parent_issue_url": f"https://api.github.com{parent.path}"
            if parent
            else None,
        }

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert method == "GET"
        assert payload is None
        if path not in self.pages:
            raise subprocess.CalledProcessError(1, ["gh"])
        return cast("Json", self.pages[path])

    def graphql(self, query: str, variables: Json) -> Json:
        raise AssertionError(query, variables)


def fake_for_link() -> LinkFake:
    api = LinkFake()
    api.put(PARENT, kind="Feature")
    api.put(CHILD)
    api.pages["/repos/example/demo"] = {
        "full_name": "example/demo",
        "visibility": "public",
    }
    api.pages["/repos/example/secret"] = {
        "full_name": "example/secret",
        "visibility": "private",
    }
    return api


@pytest.mark.parametrize(
    ("target", "message"),
    [
        (PARENT, "is a pull request"),
        (PRIVATE, "cannot name a private duplicate target"),
    ],
)
def test_duplicate_refuses_invalid_target(
    target: issue_client.IssueRef,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = fake_for_link()
    api.put(PRIVATE)
    api.pages[PARENT.path] = {"id": 1001, "pull_request": {}}
    monkeypatch.setattr(issues, "GitHubClient", lambda: api)

    argv = ["issue", "link", CHILD.issue_id, "--duplicate-of", target.issue_id]
    assert cli.main(argv) == 1
    assert message in capsys.readouterr().err


def test_sub_issue_returns_numeric_ids() -> None:
    api = fake_for_link()

    assert checks.check_sub_issue(api, PARENT, CHILD) == (1001, 1002)


def test_second_parent_is_refused() -> None:
    api = fake_for_link()
    api.put(CHILD, parent=issue_client.IssueRef("example", "demo", 9))

    with pytest.raises(Refused, match="already has a parent"):
        issues.link_sub_issue(PARENT, CHILD, client=api)


def test_unreadable_endpoint_is_refused() -> None:
    api = fake_for_link()
    del api.pages[CHILD.path]

    with pytest.raises(Refused, match="cannot read"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_endpoint_without_numeric_id_is_refused() -> None:
    api = fake_for_link()
    api.pages[CHILD.path] = {"id": "node"}

    with pytest.raises(Refused, match="cannot read"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_changed_version_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="changed since it was read"):
        checks.check_sub_issue(api, PARENT, CHILD, versions={CHILD.issue_id: "v0"})


def test_matching_version_is_accepted() -> None:
    api = fake_for_link()

    assert checks.check_sub_issue(api, PARENT, CHILD, versions={CHILD.issue_id: "v1"})


def test_illegal_parent_type_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Task")

    with pytest.raises(Refused, match="cannot have a parent of type Task"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_depth_limit_is_refused() -> None:
    api = fake_for_link()
    above = None
    for number in range(100, 100 + checks.MAX_DEPTH - 1):
        ref = issue_client.IssueRef("example", "demo", number)
        api.put(ref, kind="Feature", parent=above)
        above = ref
    api.put(PARENT, kind="Feature", parent=above)

    with pytest.raises(Refused, match="deeper than 8 levels"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_depth_at_the_limit_is_accepted() -> None:
    api = fake_for_link()
    above = None
    for number in range(100, 100 + checks.MAX_DEPTH - 2):
        ref = issue_client.IssueRef("example", "demo", number)
        api.put(ref, kind="Feature", parent=above)
        above = ref
    api.put(PARENT, kind="Feature", parent=above)

    assert checks.check_sub_issue(api, PARENT, CHILD) == (1001, 1002)


@pytest.mark.parametrize("descendant_children", [0, 1])
def test_adding_a_subtree_checks_the_depth_of_its_descendants(
    descendant_children: int,
) -> None:
    api = fake_for_link()
    above = None
    for number in range(100, 100 + checks.MAX_DEPTH - 3):
        ref = issue_client.IssueRef("example", "demo", number)
        api.put(ref, kind="Feature", parent=above)
        above = ref
    api.put(PARENT, kind="Feature", parent=above)
    api.put(CHILD, children=1)
    descendant = issue_client.IssueRef("example", "demo", 10)
    api.put(descendant, parent=CHILD, children=descendant_children)
    api.pages[f"{CHILD.path}/sub_issues?per_page=100"] = [api.pages[descendant.path]]

    if descendant_children:
        with pytest.raises(Refused, match="deeper than 8 levels"):
            checks.check_sub_issue(api, PARENT, CHILD)
    else:
        assert checks.check_sub_issue(api, PARENT, CHILD) == (1001, 1002)


def test_sub_issue_cycle_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Feature", parent=CHILD)
    api.put(CHILD, kind="Feature")

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_self_sub_issue_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_sub_issue(api, PARENT, PARENT)


def test_child_limit_is_refused() -> None:
    api = fake_for_link()
    api.put(PARENT, kind="Feature", children=checks.MAX_CHILDREN)

    with pytest.raises(Refused, match="already has 100 sub-issues"):
        checks.check_sub_issue(api, PARENT, CHILD)


def test_dependency_returns_numeric_ids() -> None:
    api = fake_for_link()
    api.pages[f"{CHILD.path}/dependencies/blocked_by?per_page=100"] = []
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = []

    assert checks.check_dependency(api, CHILD, PARENT) == (1002, 1001)


def test_cross_repository_dependency_on_private_issue_is_refused() -> None:
    api = fake_for_link()
    api.put(PRIVATE)

    with pytest.raises(Refused, match="public issue cannot depend on a private"):
        checks.check_dependency(api, CHILD, PRIVATE)


def test_cross_repository_dependency_from_private_issue_is_accepted() -> None:
    api = fake_for_link()
    api.put(PRIVATE)
    api.pages[f"{PRIVATE.path}/dependencies/blocked_by?per_page=100"] = []
    api.pages[f"{CHILD.path}/dependencies/blocked_by?per_page=100"] = []

    assert checks.check_dependency(api, PRIVATE, CHILD) == (1003, 1002)


def test_dependency_cycle_is_refused() -> None:
    api = fake_for_link()
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = [
        {"id": 1002, "number": 2, "repository_url": "https://x/repos/example/demo"}
    ]
    api.pages[f"{CHILD.path}/dependencies/blocked_by?per_page=100"] = []

    with pytest.raises(Refused, match="would form a cycle"):
        issues.link_dependency(CHILD, PARENT, client=api)


def test_transitive_dependency_cycle_with_a_shared_blocker_is_refused() -> None:
    api = fake_for_link()
    intermediate = issue_client.IssueRef("example", "demo", 4)
    shared = issue_client.IssueRef("example", "demo", 5)
    api.put(intermediate)
    api.put(shared)
    api.pages[f"{PARENT.path}/dependencies/blocked_by?per_page=100"] = [
        api.pages[shared.path],
        api.pages[intermediate.path],
    ]
    api.pages[f"{intermediate.path}/dependencies/blocked_by?per_page=100"] = [
        api.pages[shared.path],
        api.pages[CHILD.path],
    ]
    api.pages[f"{shared.path}/dependencies/blocked_by?per_page=100"] = []

    with pytest.raises(Refused, match="would form a cycle"):
        checks.check_dependency(api, CHILD, PARENT)


def test_self_dependency_is_refused() -> None:
    api = fake_for_link()

    with pytest.raises(Refused, match="cannot depend on itself"):
        checks.check_dependency(api, CHILD, CHILD)
