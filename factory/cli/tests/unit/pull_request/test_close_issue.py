# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for tbhbdev issue creation and issue relationships."""

import json
import os
import subprocess
from functools import partial
from typing import TYPE_CHECKING, override
from unittest.mock import ANY, Mock, call, patch

import pytest
import unit.content.test_issues as issue_support
from unit.content.test_issues import CHILD, ITEM, REF, RecordingClient, create_demo
from unit.pull_request.test_close import ENV
from unit.pull_request.test_close import gh as close_gh
lazy from pytest_mock import MockerFixture

from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.content import issue_client as github_client
from tbhbdev.content import issues as cw
from tbhbdev.content.issue.journal import IssueJournal, JournalConflict
from tbhbdev.pull_request import close, issue_creation, relationship
from tbhbdev.testing.files import read_jsonl
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path


gh = close_gh
scans = issue_support.scans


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

    monkeypatch.setitem(relationship.RELATIONSHIP_WRITES, "link-sub", refuse)
    assert close.main(["issue", "link-sub", "example/parent#7", "example/child#9"]) == 1
    assert capsys.readouterr() == ("", f"{message}\n")


@pytest.mark.usefixtures("scans")
def test_issue_relationship_reports_api_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    def fail(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert argv == ["gh", "api", "--method", "GET", "/repos/example/other/issues/9"]
        raise subprocess.CalledProcessError(4, argv, stderr="issue missing\n")

    monkeypatch.setattr(cw.subprocess, "run", fail)
    args = ["issue", "unlink-sub", "example/demo#7", "example/other#9"]
    assert close.main(args, prog="tbhbdev issue") == 4
    out, err = capsys.readouterr()
    assert (out, err.splitlines()[0]) == ("", "issue missing")
    assert err.splitlines()[1].startswith("request ID ")
    assert not (tmp_path / "audit.jsonl").exists()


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
    monkeypatch.setitem(relationship.RELATIONSHIP_WRITES, "block", write)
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


@pytest.mark.parametrize(
    "case",
    [
        ("link-sub", ["#7", "#9"], ["#9", "--parent", "#7"]),
        ("unlink-sub", ["#7", "#9"], ["#9", "--parent", "#7", "--remove"]),
        ("block", ["#7", "--by", "#9"], ["#7", "--blocked-by", "#9"]),
        ("block", ["#9", "--blocking", "#7"], ["#7", "--blocked-by", "#9"]),
        ("unblock", ["#7", "--by", "#9"], ["#7", "--blocked-by", "#9", "--remove"]),
        (
            "unblock",
            ["#9", "--blocking", "#7"],
            ["#7", "--blocked-by", "#9", "--remove"],
        ),
    ],
)
@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.usefixtures("gh")
def test_issue_link_matches_old_spellings(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, list[str], list[str]],
    dry_run: bool,
) -> None:
    verb, old, new = case
    write = Mock(return_value={"id": 5} if dry_run else None)
    monkeypatch.setitem(relationship.RELATIONSHIP_WRITES, verb, write)
    flags = ["--dry-run"] if dry_run else []
    outputs = []
    for argv in (["issue", verb, *old, *flags], ["issue", "link", *new, *flags]):
        assert close.main(argv) == 0
        outputs.append(capsys.readouterr())
    assert outputs[0].out == ('{"id": 5}\n' if dry_run else "")
    assert not outputs[0].err
    assert not outputs[1].err
    if dry_run:
        assert outputs[0] == outputs[1]
    else:
        parent = verb.endswith("-sub")
        issue, target = (9, 7) if parent else (7, 9)
        forward, reverse = (
            ("parent", "sub_issue") if parent else ("blocked_by", "blocks")
        )
        assert json.loads(outputs[1].out) == {
            "issue": f"tbhb-dev/tbhbdev#{issue}",
            "target": f"tbhb-dev/tbhbdev#{target}",
            "forward": forward,
            "reverse": reverse,
        }
    assert write.call_args_list[0] == write.call_args_list[1]
    assert write.call_args.kwargs == {"caller": "tbhbdev issue", "dry_run": dry_run}


def test_issue_link_needs_one_relation(capsys: pytest.CaptureFixture[str]) -> None:
    for extra in (["--remove"], ["--parent", "#7", "--blocked-by", "#8"]):
        with pytest.raises(SystemExit) as exc:
            close.main(["issue", "link", "#9", *extra])
        assert exc.value.code == 2
    assert (
        "one of the arguments --parent --blocked-by --duplicate-of"
        in capsys.readouterr().err
    )


ISSUE_REPO = "example/work-private"
ISSUE_TITLE = "Improve weekly report delivery"
ISSUE_BODY = "criteria:\n- Reports reach every team\nevidence:\n### Delivery notes\n"
CREATED_ISSUE = f"https://github.com/{ISSUE_REPO}/issues/9\n9\n"


def _create(
    argv: list[str], *, prog: str = "tbhbdev issue", env: Mapping[str, str] = ENV
) -> int:
    assert argv[:2] == ["issue", "create"]
    return issue_creation.main(argv[2:], prog, env=env)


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
    other = "/repos/example/public-parent"
    public = "/repos/example/public-repo"
    responses: dict[tuple[str, str], Json] = {
        ("GET", repo): {"full_name": ISSUE_REPO, "visibility": "private"},
        ("GET", other): {"full_name": "example/public-parent", "visibility": "public"},
        ("GET", public): {"full_name": "example/public-repo", "visibility": "public"},
        ("POST", f"{repo}/issues"): {"number": 9},
        ("POST", f"{public}/issues"): {"number": 9},
        ("GET", f"{repo}/issues/9"): {"id": 123, "type": {"name": "Epic"}},
        ("GET", f"{public}/issues/9"): {"id": 123, "type": {"name": "Chore"}},
        ("GET", f"{repo}/issues/8"): {"id": 122, "type": {"name": "Epic"}},
        ("GET", f"{other}/issues/8"): {"id": 124, "type": {"name": "Epic"}},
        ("POST", f"{repo}/issues/8/sub_issues"): {},
        ("POST", f"{other}/issues/8/sub_issues"): {},
    }

    def respond(method: str, path: str, _payload: Json | None = None) -> Json:
        return responses[method, path]

    client = Mock(spec=issue_creation.GitHubClient, rest=Mock(side_effect=respond))
    monkeypatch.setattr(close.content, "GitHubClient", lambda: client)
    monkeypatch.setattr(issue_creation, "GitHubClient", lambda: client)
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
    assert _create([*issue_args, "--parent", "8"], env=ENV) == 1
    assert capsys.readouterr() == ("", f"Refused issue: {finding}\n")
    issue_client.rest.assert_not_called()


@pytest.mark.parametrize("issue_type", ["Chore", "Research", "Decision", "Plan"])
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
        _create([*issue_args, "--type", issue_type, "--parent", "8", "--dry-run"]) == 0
    )
    out, err = capsys.readouterr()
    assert json.loads(out) == {
        "title": ISSUE_TITLE,
        "body": body,
        "type": issue_type,
        "labels": [],
        "parent": f"{ISSUE_REPO}#8",
    }
    assert err == (
        "" if issue_type == "Chore" else f"no schema check for type {issue_type}\n"
    )
    issue_client.rest.assert_called_once_with("GET", f"/repos/{ISSUE_REPO}")
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("parent", [None, "8", "example/public-parent#8"])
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
    assert _create(argv, env=ENV) == 0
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
        parent_repo = "example/public-parent" if "#" in parent else ISSUE_REPO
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
    assert [
        (e["verb"], e["caller"], e["repo"], e["number"])
        for e in read_jsonl(tmp_path / "audit.jsonl")
    ] == expected


@pytest.mark.usefixtures("gh", "issue_client")
def test_issue_create_links_the_blocker(
    issue_args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    link = Mock()
    monkeypatch.setattr(close.content, "link_dependency", link)
    assert _create([*issue_args, "--blocked-by", "5"], env=ENV) == 0
    blocked, blocker = link.call_args.args
    assert (blocked.number, blocker.number) == (9, 5)


@pytest.mark.usefixtures("gh")
def test_issue_create_reports_issue_before_link_refusal(
    issue_args: list[str],
    issue_client: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    public_repo = "example/public-repo"
    assert (
        _create(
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
            assert _create(issue_args, env=ENV) == 0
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
    def graphql(self, query: str, variables: Json) -> Json:
        if variables.get("field") == "F2":
            message = "boom"
            raise RuntimeError(message)
        return super().graphql(query, variables)


@pytest.mark.usefixtures("issue_client")
def test_journal_resumes_only_pending_project_fields(tmp_path: Path) -> None:
    journal = IssueJournal(root=tmp_path / "journal")
    fields: dict[str, Json] = {"F1": {"text": "1"}, "F2": {"text": "2"}}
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


_UNPROCESSABLE = '{"errors":[{"type":"UNPROCESSABLE"}]}'


@pytest.mark.usefixtures("scans")
def test_project_adopts_existing_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = RecordingClient()
    visibility = {"data": {"node": {"id": "PROJECT", "public": True}}}
    error = subprocess.CalledProcessError(1, "gh", output=_UNPROCESSABLE)
    first_page = {
        "nodes": [None, {"id": "OTHER_ITEM", "project": {"id": "OTHER"}}],
        "pageInfo": {"hasNextPage": True, "endCursor": "next"},
    }
    last_page = {
        "nodes": [{"id": "EXISTING", "project": {"id": "PROJECT"}}],
        "pageInfo": {"hasNextPage": False, "endCursor": None},
    }
    graphql = Mock(
        side_effect=[
            visibility,
            error,
            {"data": {"node": {"projectItems": first_page}}},
            {"data": {"node": {"projectItems": last_page}}},
            {},
        ]
    )
    monkeypatch.setattr(client, "graphql", graphql)
    journal = IssueJournal(root=tmp_path / "journal")
    value: Json = {"singleSelectOptionId": "OPTION"}
    with journal.request("adopt"):
        cw.add_to_project(REF, "PROJECT", {"FIELD": value}, client=client)
        cw.add_to_project(REF, "PROJECT", {"FIELD": value}, client=client)

    assert graphql.call_args_list == [
        call(ANY, {"project": "PROJECT"}),
        call(cw.ADD_ITEM, {"project": "PROJECT", "content": "ISSUE"}),
        call(ANY, {"content": "ISSUE", "cursor": None}),
        call(ANY, {"content": "ISSUE", "cursor": "next"}),
        call(
            cw.SET_FIELD,
            {
                "project": "PROJECT",
                "item": "EXISTING",
                "field": "FIELD",
                "value": value,
            },
        ),
    ]
    receipt = journal.receipt("adopt")
    assert receipt is not None
    assert receipt.data["project_item_id"] == "EXISTING"


@pytest.mark.parametrize(
    ("stdout", "lookup"),
    [
        (None, False),
        ("invalid JSON", False),
        ("[]", False),
        ('{"errors":[{"type":"FORBIDDEN"}]}', False),
        (_UNPROCESSABLE, True),
    ],
)
@pytest.mark.usefixtures("scans")
def test_project_preserves_add_error_without_matching_item(
    stdout: str | None, lookup: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = RecordingClient()
    error = subprocess.CalledProcessError(1, "gh", output=stdout)
    graphql = Mock(side_effect=[error, {"data": {"node": None}}])
    monkeypatch.setattr(client, "graphql", graphql)

    with pytest.raises(subprocess.CalledProcessError) as caught:
        cw.add_to_project(REF, "PROJECT", client=client)

    assert caught.value is error
    assert graphql.call_count == (2 if lookup else 1)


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
    assert _create(issue_args, env=ENV) == 4
    assert capsys.readouterr() == ("", "API error\n")


@pytest.mark.usefixtures("gh")
def test_issue_create_reports_missing_file(
    issue_args: list[str],
    issue_client: Mock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        _create([*issue_args, "--body-file", str(tmp_path / "missing.md")], env=ENV)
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
        ("--parent", "#0", "expected owner/repo#N or #N"),
        ("--blocked-by", "0", "expected owner/repo#N or #N"),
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
        _create([*issue_args, flag, value], env=ENV)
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
        _create(issue_args, env=ENV)
    assert exc.value.code == 2
    assert capsys.readouterr().err.endswith(
        f"the following arguments are required: {flag}\n"
    )


def test_issue_create_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        _create(["issue", "create", "--help"], prog="prog issue")
    assert exc.value.code == 0
    output = capsys.readouterr().out
    assert "--repo OWNER/REPO" in output
    assert "--body-file FILE" in output
    assert "--parent N|#N|OWNER/REPO#N" in output
    assert "--blocked-by N|#N|OWNER/REPO#N" in output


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
    assert _create([*issue_args, "--type", "Task"], env=ENV) == 1
    assert capsys.readouterr() == (
        "",
        "Refused issue: Task requires a parent (count 0)\n",
    )
    issue_client.rest.assert_not_called()


TASK_BODY = "verification:\n- Reports arrive on time\n"


def override_rest(client: Mock, overrides: dict[tuple[str, str], Json]) -> None:
    original: Callable[..., Json] = client.rest.side_effect

    def respond(method: str, path: str, payload: Json | None = None) -> Json:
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
    assert _create(argv, env=ENV) == 1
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
            ("GET", f"/repos/{ISSUE_REPO}/issues/8"): {
                "id": 122,
                "type": {"name": parent_type},
            },
            ("GET", f"/repos/{ISSUE_REPO}/issues/9"): {
                "id": 123,
                "type": {"name": "Task"},
            },
        },
    )
    argv = [*issue_args, "--type", "Task", "--parent", "8"]
    assert _create(argv, env=ENV) == 0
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
        _create(issue_args, env={})
    issue_client.rest.assert_not_called()


def test_issue_create_has_no_worker_path() -> None:
    with pytest.raises(SystemExit) as caught:
        _create(["issue", "create", "--worker-workflow", "w"])
    assert caught.value.code == 2


@pytest.mark.usefixtures("scans")
class TestDefaultIssueClient:
    """Exercise the default client used by issue writes."""

    def test_default_client(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls: list[tuple[list[str], Json | None, dict[str, str] | None]] = []
        token_requests: list[tuple[str, bool]] = []
        app_cred, project_cred = "example-issues-app", "example-issues-project"
        caller_cred = "caller-login"
        monkeypatch.setenv("GH_TOKEN", caller_cred)
        monkeypatch.setenv("GITHUB_TOKEN", "caller-env")

        def fake_write_token(repository: str, *, projects: bool = False) -> str:
            token_requests.append((repository, projects))
            return project_cred if projects else app_cred

        monkeypatch.setattr(agent_credentials, "issues_write_token", fake_write_token)

        responses: dict[str, Json] = {
            "graphql": ITEM,
            "/repos/example/demo": {
                "full_name": "example/demo",
                "visibility": "public",
            },
            "/repos/example/other": {
                "full_name": "example/other",
                "visibility": "public",
            },
            CHILD.path: {"id": 456},
        }

        def run(
            argv: list[str], *, env: dict[str, str] | None = None, **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            assert all(kwargs[k] is True for k in ("capture_output", "text"))
            payload = json.loads(str(kwargs["input"]))
            calls.append((argv, payload, env))
            result = responses.get(
                argv[4], {"number": 7, "id": 123, "node_id": "ISSUE"}
            )
            return subprocess.CompletedProcess(argv, 0, json.dumps(result))

        monkeypatch.setattr(github_client.subprocess, "run", run)
        create_demo()
        cw.add_comment(REF, "Comment")
        cw.close_issue(REF, "completed")
        cw.link_sub_issue(REF, CHILD)
        cw.add_to_project(REF, "PROJECT")
        get_repo = ["gh", "api", "--method", "GET", "/repos/example/demo"]
        assert calls[0][:2] == (get_repo, None)
        read_env = calls[0][2]
        assert read_env
        assert read_env["GH_TOKEN"] == caller_cred
        post_repo = ["gh", "api", "--method", "POST", "/repos/example/demo/issues"]
        assert calls[1][:2] == (
            [*post_repo, "--input", "-"],
            {"title": "Title", "body": "Body", "type": "Task", "labels": []},
        )
        assert calls[1][2]
        assert calls[1][2]["GH_TOKEN"] == app_cred
        assert "GITHUB_TOKEN" not in calls[1][2]
        assert (["gh", "api", "--method", "GET", REF.path], None, read_env) in calls
        assert calls[-1][1] == {
            "query": cw.ADD_ITEM,
            "variables": {"project": "PROJECT", "content": "ISSUE"},
        }
        assert calls[-1][2]
        assert calls[-1][2]["GH_TOKEN"] == project_cred
        assert token_requests == [("example/demo", False)] * 4 + [
            ("example/demo", True)
        ]

        client = github_client.GitHubClient()
        client.rest("POST", "/repos/example/demo/issues", {"title": "Cached"})
        client.rest("POST", "/repos/example/demo/issues", {"title": "Cached 2"})
        client.graphql("query { viewer { login } }", {})
        assert len(token_requests) == 6
        assert calls[-1][2] == read_env
        with pytest.raises(cw.Refused, match="cannot determine repository"):
            client.rest("POST", "other/path", {})

        monkeypatch.delenv("TBHBDEV_AUDIT_LOG")
        monkeypatch.setenv("HOME", str(tmp_path))
        cw.add_comment(REF, "Default audit")
        assert (tmp_path / ".local/state/tbhb/content-audit.jsonl").is_file()

    def test_writes_fail_without_issues_app_and_reads_still_work(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls: list[list[str]] = []

        def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            calls.append(argv)
            data: Json = {"number": 7, "id": 123, "node_id": "ISSUE", "body": ""}
            if argv[4] == "/repos/example/demo":
                data = {"full_name": "example/demo", "visibility": "public"}
            return subprocess.CompletedProcess(argv, 0, json.dumps(data))

        monkeypatch.setattr(github_client.subprocess, "run", run)
        monkeypatch.setattr(
            agent_credentials.agent_settings,
            "load",
            Mock(side_effect=agent_credentials.userconfig.ConfigError("no config")),
        )
        repo = cw.GitHubClient().rest("GET", "/repos/example/demo")
        assert repo["full_name"] == "example/demo"
        dry = create_demo(dry_run=True)
        assert isinstance(dry, dict)
        assert dry["title"] == "Title"
        calls.clear()
        with pytest.raises(cw.Refused, match="no config"):
            create_demo()
        assert calls == [["gh", "api", "--method", "GET", "/repos/example/demo"]]
        assert not (tmp_path / "audit.jsonl").exists()

    def test_failed_writes(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(
            agent_credentials, "issues_write_token", Mock(return_value="app-cred")
        )
        monkeypatch.setattr(
            github_client.subprocess,
            "run",
            Mock(side_effect=subprocess.CalledProcessError(1, "gh")),
        )
        with pytest.raises(subprocess.CalledProcessError):
            cw.close_issue(REF, "completed", comment="Accepted scan")
        assert not (tmp_path / "audit.jsonl").exists()

        def graph_error(
            argv: list[str], **_kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            result = (
                {"errors": [{"message": "failed"}]}
                if argv[4] == "graphql"
                else {"node_id": "ISSUE"}
            )
            return subprocess.CompletedProcess(argv, 0, json.dumps(result))

        monkeypatch.setattr(github_client.subprocess, "run", graph_error)
        with pytest.raises(RuntimeError, match="GitHub GraphQL write failed"):
            cw.add_to_project(REF, "PROJECT")
        assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.usefixtures("scans")
def test_issue_relationship_resumes_with_a_durable_receipt(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    class Failing(RecordingClient):
        down: bool = True

        @override
        def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
            if method == "DELETE" and self.down:
                raise subprocess.CalledProcessError(4, "gh", stderr="down\n")
            return super().rest(method, path, payload)

    client = Failing()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    argv = ["issue", "unlink-sub", "example/demo#7", "example/other#9"]
    argv += ["--request-id", "retry"]
    assert close.main(argv, prog="tbhbdev issue") == 4
    assert capsys.readouterr().err == "down\nrequest ID retry\n"
    pending = IssueJournal().receipt("retry")
    assert pending is not None
    assert pending.completed_steps == ("resolve_endpoint",)
    assert pending.pending_steps == ("unlink_sub_issue",)

    client.down = False
    assert close.main(argv, prog="tbhbdev issue") == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["opaque_marker"] == pending.opaque_marker
    assert (receipt["completed_steps"], receipt["pending_steps"]) == (
        ["resolve_endpoint", "unlink_sub_issue"],
        [],
    )
    writes = len(client.calls)
    assert close.main(argv, prog="tbhbdev issue") == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert len(client.calls) == writes


@pytest.mark.usefixtures("scans")
def test_duplicate_link_resumes_with_a_durable_receipt(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    client = RecordingClient()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    argv = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
    argv += ["--request-id", "dup"]
    assert close.main(argv, prog="tbhbdev issue") == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["completed_steps"] == ["link_duplicate"]
    writes = len(client.calls)
    assert writes
    assert close.main(argv, prog="tbhbdev issue") == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert len(client.calls) == writes


@pytest.mark.usefixtures("scans")
def test_multi_blocker_failure_reports_the_batch_request_id(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    class Failing(RecordingClient):
        @override
        def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
            if method == "POST" and path.endswith("/dependencies/blocked_by"):
                raise subprocess.CalledProcessError(4, "gh", stderr="down\n")
            return super().rest(method, path, payload)

    client = Failing()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    argv = ["issue", "link", "example/demo#7", "--blocked-by", "example/other#9"]
    argv += ["--blocked-by", "example/other#10", "--request-id", "batch"]
    assert close.main(argv, prog="tbhbdev issue") == 4
    assert capsys.readouterr().err.endswith("request ID batch\n")


def _unmark_reply(state: str) -> Json:
    return {"data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": state}}}}


@pytest.mark.usefixtures("scans")
def test_duplicate_removal_resumes_at_the_reopen(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    class Reopening(RecordingClient):
        down: bool = True
        unmarks: int = 0

        @override
        def graphql(self, query: str, variables: Json) -> Json:
            if "unmarkIssueAsDuplicate(" in query:
                self.unmarks += 1
                return _unmark_reply("CLOSED")
            if "reopenIssue(" in query and self.down:
                raise subprocess.CalledProcessError(4, "gh", stderr="down\n")
            return super().graphql(query, variables)

    client = Reopening()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    argv = ["issue", "link", "example/demo#7", "--duplicate-of", "example/other#9"]
    argv += ["--remove", "--request-id", "undup"]
    assert close.main(argv, prog="tbhbdev issue") == 4
    capsys.readouterr()
    pending = IssueJournal().receipt("undup")
    assert pending is not None
    assert pending.pending_steps == ("reopen_duplicate",)

    client.down = False
    assert close.main(argv, prog="tbhbdev issue") == 0
    receipt = json.loads(capsys.readouterr().out)["receipt"]
    assert receipt["pending_steps"] == []
    assert client.unmarks == 1


@pytest.mark.usefixtures("scans")
def test_rejected_duplicate_removal_lets_the_operator_correct_the_target(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    class Rejecting(RecordingClient):
        rejecting: bool = True

        @override
        def graphql(self, query: str, variables: Json) -> Json:
            if "unmarkIssueAsDuplicate(" in query:
                if self.rejecting:
                    message = "GitHub GraphQL write failed"
                    raise RuntimeError(message)
                return _unmark_reply("OPEN")
            return super().graphql(query, variables)

    client = Rejecting()
    mocker.patch.object(cw, "GitHubClient", autospec=True, return_value=client)
    argv = ["issue", "link", "example/demo#7", "--remove", "--request-id", "undup"]
    wrong = [*argv, "--duplicate-of", "example/other#8"]
    assert close.main(wrong, prog="tbhbdev issue") != 0
    capsys.readouterr()
    assert IssueJournal().receipt("undup") is None

    client.rejecting = False
    fixed = [*argv, "--duplicate-of", "example/other#9"]
    assert close.main(fixed, prog="tbhbdev issue") == 0
