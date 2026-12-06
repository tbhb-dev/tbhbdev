# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for tbhbdev issue creation and issue relationships."""

import json
import os
import subprocess
from functools import partial
from typing import TYPE_CHECKING, override
from unittest.mock import Mock, call, patch

import pytest
from unit.content.test_issues import REF, RecordingClient
from unit.pull_request.test_close import ENV
from unit.pull_request.test_close import gh as close_gh

from tbhbdev.content.issue_journal import IssueJournal, JournalConflict
from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


gh = close_gh


@pytest.mark.parametrize(
    ("verb", "arguments"),
    [
        ("link-sub", ("PARENT CHILD",)),
        (
            "block",
            ("--by BLOCKER", "--blocked-by BLOCKER", "--blocking BLOCKED", " ISSUE\n"),
        ),
    ],
)
def test_issue_relationship_usage(
    verb: str, arguments: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        close.main(["issue", verb, "--help"], prog="prog")
    assert exc.value.code == 0
    output = capsys.readouterr().out
    for argument in arguments:
        assert argument in output


def test_issue_relationship_reports_refusal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    message = "Cannot link example/child#9 under example/parent#7: visibility refused"

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise close.content.Refused(message)

    monkeypatch.setitem(close.RELATIONSHIP_WRITES, "link-sub", refuse)
    assert close.main(["issue", "link-sub", "example/parent#7", "example/child#9"]) == 1
    assert capsys.readouterr() == ("", f"{message}\n")


@pytest.mark.parametrize("case", [({}, True, 0), (None, False, 0), (None, True, 4)])
@pytest.mark.usefixtures("gh")
def test_issue_blocks_using_local_references(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[dict[str, int] | None, bool, int],
) -> None:
    result, dry_run, code = case
    error = subprocess.CalledProcessError(code, "gh", stderr="API error\n")
    write = Mock(return_value=result, side_effect=error if code else None)
    monkeypatch.setitem(close.RELATIONSHIP_WRITES, "block", write)
    argv = ["issue", "block", "#7", "--blocking", "#9"]
    assert close.main([*argv, "--dry-run"] if dry_run else argv) == code
    expected = ("{}\n" if result is not None else "", error.stderr if code else "")
    assert capsys.readouterr() == expected
    write.assert_called_once_with(
        close.content.IssueRef("tbhb-dev", "tbhbdev", 9),
        close.content.IssueRef("tbhb-dev", "tbhbdev", 7),
        caller="tbhbdev issue",
        dry_run=dry_run,
    )


ISSUE_REPO = "tbhb-dev/work-private"
ISSUE_TITLE = "Improve weekly report delivery"
ISSUE_BODY = "criteria:\n- Reports reach every team\nevidence:\n### Delivery notes\n"
CREATED_ISSUE = f"https://github.com/{ISSUE_REPO}/issues/9\n9\n"


@pytest.fixture
def issue_args(tmp_path: Path) -> list[str]:
    body = tmp_path / "body.md"
    body.write_text(ISSUE_BODY, encoding="utf-8")
    return [
        "issue",
        "create",
        "--repo",
        ISSUE_REPO,
        "--title",
        ISSUE_TITLE,
        "--body-file",
        str(body),
        "--type",
        "Chore",
    ]


@pytest.fixture
def issue_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Mock:
    repo = f"/repos/{ISSUE_REPO}"
    other = "/repos/tbhb-dev/tbhbdev"
    public = "/repos/tbhb-dev/public-repo"
    responses: dict[tuple[str, str], close.content.Json] = {
        ("GET", repo): {"full_name": ISSUE_REPO, "visibility": "private"},
        ("GET", other): {"full_name": "tbhb-dev/tbhbdev", "visibility": "public"},
        ("GET", public): {"full_name": "tbhb-dev/public-repo", "visibility": "public"},
        ("POST", f"{repo}/issues"): {"number": 9},
        ("POST", f"{public}/issues"): {"number": 9},
        ("GET", f"{repo}/issues/9"): {"id": 123, "type": {"name": "Feature"}},
        ("GET", f"{public}/issues/9"): {"id": 123, "type": {"name": "Chore"}},
        ("GET", f"{repo}/issues/8"): {"type": {"name": "Epic"}},
        ("GET", f"{other}/issues/8"): {"type": {"name": "Epic"}},
        ("POST", f"{repo}/issues/8/sub_issues"): {},
        ("POST", f"{other}/issues/8/sub_issues"): {},
    }

    def respond(
        method: str, path: str, _payload: close.content.Json | None = None
    ) -> close.content.Json:
        return responses[method, path]

    client = Mock(spec=close.content.Client, rest=Mock(side_effect=respond))
    monkeypatch.setattr(close.content, "GhClient", lambda: client)
    monkeypatch.setattr(close.content, "_scan", Mock())
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    return client


@pytest.mark.parametrize(
    "case",
    [
        ("criteria: bad", "criteria and verification must use list items (count 1)"),
        ("", "criteria must be 1 to 3 (count 0)"),
        (
            ISSUE_BODY + "blocked-by: another\n",
            "unknown blocked-by target (count 1)",
        ),
    ],
)
@pytest.mark.usefixtures("gh")
def test_issue_create_refuses_invalid_blocks(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str],
) -> None:
    body, finding = case
    (tmp_path / "body.md").write_text(body, encoding="utf-8")
    assert close.main([*issue_args, "--parent", "8"], env=ENV) == 1
    assert capsys.readouterr() == ("", f"Refused issue: {finding}\n")
    issue_client.rest.assert_not_called()


@pytest.mark.parametrize("issue_type", ["Chore", "Research", "Decision"])
@pytest.mark.usefixtures("gh")
def test_issue_create_dry_run(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    issue_type: str,
) -> None:
    body = ISSUE_BODY if issue_type == "Chore" else "Free-form Markdown\n"
    (tmp_path / "body.md").write_text(body, encoding="utf-8")
    assert (
        close.main([*issue_args, "--type", issue_type, "--parent", "8", "--dry-run"])
        == 0
    )
    out, err = capsys.readouterr()
    assert json.loads(out) == {
        "title": ISSUE_TITLE,
        "body": body,
        "type": issue_type,
        "labels": [],
    }
    assert err == (
        "" if issue_type == "Chore" else f"no schema check for type {issue_type}\n"
    )
    issue_client.rest.assert_called_once_with("GET", f"/repos/{ISSUE_REPO}")
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("parent", [None, "8", "tbhb-dev/tbhbdev#8"])
@pytest.mark.usefixtures("gh")
def test_issue_create_writes_and_audits(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    parent: str | None,
) -> None:
    issue_type = "Chore" if parent is None else "Epic"
    argv = [*issue_args, "--type", issue_type, "--label", "first", "--label", "second"]
    if parent is not None:
        argv.extend(["--parent", parent, "--reason", "Track rollout"])
    assert close.main(argv, env=ENV) == 0
    assert capsys.readouterr() == (CREATED_ISSUE, "")
    rest: Mock = issue_client.rest
    writes = [entry for entry in rest.call_args_list if entry.args[0] != "GET"]
    assert writes[0] == call(
        "POST",
        f"/repos/{ISSUE_REPO}/issues",
        {
            "title": ISSUE_TITLE,
            "body": ISSUE_BODY,
            "type": issue_type,
            "labels": ["first", "second"],
        },
    )
    expected = [("create_issue", "tbhbdev issue create", ISSUE_REPO, 9)]
    if parent is None:
        assert writes[1:] == []
    else:
        parent_repo = "tbhb-dev/tbhbdev" if "#" in parent else ISSUE_REPO
        assert writes[1:] == [
            call(
                "POST",
                f"/repos/{parent_repo}/issues/8/sub_issues",
                {"sub_issue_id": 123},
            )
        ]
        caller = "tbhbdev issue create: Track rollout"
        expected = [
            ("create_issue", caller, ISSUE_REPO, 9),
            ("link_sub_issue", caller, parent_repo, 8),
        ]
    entries = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert [
        (e["verb"], e["caller"], e["repo"], e["number"])
        for e in map(json.loads, entries)
    ] == expected


@pytest.mark.usefixtures("gh")
def test_issue_create_reports_issue_before_link_refusal(
    issue_args: list[str],
    issue_client: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    public_repo = "tbhb-dev/public-repo"
    assert (
        close.main(
            [*issue_args, "--repo", public_repo, "--parent", f"{ISSUE_REPO}#8"],
            env=ENV,
        )
        == 1
    )
    refusal = (
        f"Cannot link {public_repo}#9 under {ISSUE_REPO}#8: "
        "only a private Feature can have a public leaf child\n"
    )
    output = f"https://github.com/{public_repo}/issues/9\n9\n"
    assert capsys.readouterr() == (output, refusal)
    rest: Mock = issue_client.rest
    assert [args for args in rest.call_args_list if args.args[0] != "GET"] == [
        call(
            "POST",
            f"/repos/{public_repo}/issues",
            {
                "title": ISSUE_TITLE,
                "body": ISSUE_BODY,
                "type": "Chore",
                "labels": [],
            },
        ),
    ]


@pytest.mark.usefixtures("gh")
def test_issue_create_replays_journal_receipt(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    journal = IssueJournal(cache_dir=cache)
    with journal.request("req-1", expected_revision=0, origin="vault:f1"):
        for _ in range(2):
            assert close.main(issue_args, env=ENV) == 0
            assert capsys.readouterr() == (CREATED_ISSUE, "")
    rest: Mock = issue_client.rest
    [write] = [entry for entry in rest.call_args_list if entry.args[0] == "POST"]
    assert "origin" not in write.args[2]
    assert journal.root.stat().st_mode & 0o777 == 0o700
    cache.rmdir()
    journal = IssueJournal(cache_dir=cache)
    issue_id = f"{ISSUE_REPO}#9"
    assert journal.origin_of(issue_id) == "vault:f1"
    receipt = journal.receipt("req-1")
    assert receipt is not None
    assert receipt.issue_id == issue_id
    assert receipt.origin == "vault:f1"
    assert receipt.status == "completed"
    assert receipt.completed_steps == ("create_issue",)
    assert receipt.revisions["current"] == 1
    assert all((receipt.request_digest, receipt.opaque_marker))


create_issue = partial(
    close.content.create_issue, "example/demo", "T", "B", issue_type="Task"
)


class FailField(RecordingClient):
    @override
    def graphql(self, query: str, variables: close.content.Json) -> close.content.Json:
        if variables.get("field") == "F2":
            message = "boom"
            raise RuntimeError(message)
        return super().graphql(query, variables)


@pytest.mark.usefixtures("issue_client")
def test_journal_resumes_only_pending_project_fields(tmp_path: Path) -> None:
    journal = IssueJournal(root=tmp_path / "journal")
    fields: dict[str, close.content.Json] = {"F1": {"text": "1"}, "F2": {"text": "2"}}
    create = partial(create_issue, project="P", fields=fields)

    failed = FailField()
    with journal.request("rm", origin="o"), pytest.raises(RuntimeError, match="boom"):
        create(client=failed)
    assert all("origin" not in (payload or {}) for _, _, payload in failed.calls)
    journal = IssueJournal(root=journal.root)
    pending = journal.receipt("rm")
    assert pending is not None
    assert (pending.status, pending.completed_steps, pending.pending_steps) == (
        "pending",
        ("create_issue", "add_to_project", "set_project_field:F1"),
        ("set_project_field:F2",),
    )
    with journal.request("rc"), pytest.raises(JournalConflict, match="pending steps"):
        journal.reserve("d", ("s",), REF.issue_id)

    resumed = RecordingClient()
    with journal.request("rm", origin="o"):
        assert create(client=resumed) == REF
    [(method, query, variables)] = resumed.calls
    assert (method, query) == ("graphql", close.content.SET_FIELD)
    value = {"text": "2"}
    assert variables == {"project": "P", "item": "ITEM", "field": "F2", "value": value}
    done = journal.receipt("rm")
    assert done is not None
    assert (done.status, done.pending_steps) == ("completed", ())


@pytest.mark.usefixtures("issue_client")
def test_journal_conflicts_and_lock_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    journal, client = IssueJournal(), RecordingClient()
    assert journal.root == tmp_path / "journal"
    with journal.request("r1"):
        create_issue(client=client)
        with pytest.raises(JournalConflict, match="different input"):
            create_issue(client=client, labels=["changed"])
    revision_conflict = pytest.raises(JournalConflict, match="revision conflict")
    with journal.request("r2", expected_revision=0), revision_conflict:
        journal.reserve("d", ("s",), REF.issue_id)
    with pytest.raises(JournalConflict, match="no active journal request"):
        journal.reserve("d", ("s",), REF.issue_id)
    with journal.request("r3", expected_revision=1):
        assert journal.reserve("d", ("s",), REF.issue_id).revisions["current"] == 1

    with patch("os.open", wraps=os.open) as open_file, journal.lock_ids(["b", "a"]):
        opened = [entry.args[0] for entry in open_file.call_args_list]
    assert (len(opened), opened) == (2, sorted(opened))


@pytest.mark.usefixtures("gh")
def test_issue_create_reports_gh_failure(
    issue_args: list[str],
    issue_client: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    issue_client.rest = Mock(
        side_effect=subprocess.CalledProcessError(4, "gh", stderr="API error\n")
    )
    assert close.main(issue_args, env=ENV) == 4
    assert capsys.readouterr() == ("", "API error\n")


@pytest.mark.usefixtures("gh")
def test_issue_create_reports_missing_file(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        close.main([*issue_args, "--body-file", str(tmp_path / "missing.md")], env=ENV)
        == 1
    )
    out, err = capsys.readouterr()
    assert not out
    assert "missing.md" in err
    issue_client.rest.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        ("--type", "Other", "invalid choice"),
        ("--repo", "tools", "expected owner/repo"),
        ("--parent", "#8", "expected N or owner/repo#N"),
        ("--parent", "0", "expected owner/repo#N or #N"),
        ("--reason", "", "must not be blank"),
    ],
)
def test_issue_create_rejects_bad_arguments(
    issue_args: list[str],
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str],
) -> None:
    flag, value, diagnostic = case
    with pytest.raises(SystemExit) as exc:
        close.main([*issue_args, flag, value], env=ENV)
    assert exc.value.code == 2
    assert diagnostic in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--repo", "--type", "--title", "--body-file"])
def test_issue_create_requires_arguments(
    issue_args: list[str],
    capsys: pytest.CaptureFixture[str],
    flag: str,
) -> None:
    index = issue_args.index(flag)
    del issue_args[index : index + 2]
    with pytest.raises(SystemExit) as exc:
        close.main(issue_args, env=ENV)
    assert exc.value.code == 2
    assert capsys.readouterr().err.endswith(
        f"the following arguments are required: {flag}\n"
    )


def test_issue_create_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        close.main(["issue", "create", "--help"], prog="prog issue")
    assert exc.value.code == 0
    output = capsys.readouterr().out
    assert "--repo OWNER/REPO" in output
    assert "--body-file FILE" in output
    assert "--parent N|OWNER/REPO#N" in output


@pytest.mark.usefixtures("gh")
def test_issue_create_requires_task_parent(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "body.md").write_text(
        "verification:\n- Reports arrive on time\n", encoding="utf-8"
    )
    assert close.main([*issue_args, "--type", "Task"], env=ENV) == 1
    assert capsys.readouterr() == (
        "",
        "Refused issue: Task requires a parent (count 0)\n",
    )
    issue_client.rest.assert_not_called()


TASK_BODY = "verification:\n- Reports arrive on time\n"


def override_rest(
    client: Mock, overrides: dict[tuple[str, str], close.content.Json]
) -> None:
    original: Callable[..., close.content.Json] = client.rest.side_effect

    def respond(
        method: str, path: str, payload: close.content.Json | None = None
    ) -> close.content.Json:
        return overrides.get((method, path)) or original(method, path, payload)

    client.rest.side_effect = respond


@pytest.mark.parametrize(
    "case",
    [
        (parent_type, dry_run)
        for parent_type in ("Initiative", "Epic", "Task")
        for dry_run in (False, True)
    ],
)
@pytest.mark.usefixtures("gh")
def test_issue_create_refuses_barred_task_parent_before_creating(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, bool],
) -> None:
    parent_type, dry_run = case
    (tmp_path / "body.md").write_text(TASK_BODY, encoding="utf-8")
    override_rest(
        issue_client,
        {("GET", f"/repos/{ISSUE_REPO}/issues/8"): {"type": {"name": parent_type}}},
    )
    argv = [*issue_args, "--type", "Task", "--parent", "8"]
    if dry_run:
        argv.append("--dry-run")
    assert close.main(argv, env=ENV) == 1
    refusal = (
        f"Cannot create a Task under {ISSUE_REPO}#8: "
        f"a Task cannot have a parent of type {parent_type}\n"
    )
    assert capsys.readouterr() == ("", refusal)
    rest: Mock = issue_client.rest
    assert [args for args in rest.call_args_list if args.args[0] != "GET"] == []
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("parent_type", ["Feature", "Incident"])
@pytest.mark.usefixtures("gh")
def test_issue_create_links_task_under_allowed_parent(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    parent_type: str,
) -> None:
    (tmp_path / "body.md").write_text(TASK_BODY, encoding="utf-8")
    override_rest(
        issue_client,
        {
            ("GET", f"/repos/{ISSUE_REPO}/issues/8"): {"type": {"name": parent_type}},
            ("GET", f"/repos/{ISSUE_REPO}/issues/9"): {
                "id": 123,
                "type": {"name": "Task"},
            },
        },
    )
    argv = [*issue_args, "--type", "Task", "--parent", "8"]
    assert close.main(argv, env=ENV) == 0
    assert capsys.readouterr() == (CREATED_ISSUE, "")
    rest: Mock = issue_client.rest
    writes = [args for args in rest.call_args_list if args.args[0] != "GET"]
    assert [(w.args[0], w.args[1]) for w in writes] == [
        ("POST", f"/repos/{ISSUE_REPO}/issues"),
        ("POST", f"/repos/{ISSUE_REPO}/issues/8/sub_issues"),
    ]


@pytest.mark.usefixtures("gh")
def test_issue_create_requires_an_agent(
    issue_args: list[str], issue_client: Mock
) -> None:
    with pytest.raises(SystemExit, match="recognized agent session"):
        close.main(issue_args, env={})
    issue_client.rest.assert_not_called()


def test_issue_create_has_no_worker_path() -> None:
    with pytest.raises(SystemExit) as caught:
        close.build_parser("p").parse_args(
            ["issue", "create", "--worker-workflow", "w"]
        )
    assert caught.value.code == 2
