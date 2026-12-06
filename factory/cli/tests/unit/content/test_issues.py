import json
import subprocess
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Protocol, cast, override
from unittest.mock import Mock
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
from unit.content.issue_create_cases import RECOVERY_CASES, RecoveryClient

from tbhbdev.content import issue_relationships as ir
from tbhbdev.content import issues as cw
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request.close import main as close_main

pytestmark = pytest.mark.usefixtures("scans")

type Call = tuple[str, str, cw.Json | None]
REF = cw.IssueRef("example", "demo", 7)
CHILD = cw.IssueRef("example", "other", 9)
VISIBILITIES: list[str] = []
ITEM: cw.Json = {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}}
create_demo = partial(
    cw.create_issue, "example/demo", "Title", "Body", issue_type="Task"
)


@dataclass
class RecordingClient:
    calls: list[Call] = field(default_factory=list)
    body: str | None = None
    visibility: str = "private"
    full_name: str = "example/demo"
    reads: list[str] = field(default_factory=list)
    other_visibility: str = "public"
    project_public: bool | None = True
    issues: dict[str, cw.Json] = field(default_factory=dict)

    def rest(self, method: str, path: str, payload: cw.Json | None = None) -> cw.Json:
        if (method, path) == ("GET", "/repos/example/demo"):
            self.reads.append(path)
            return {"visibility": self.visibility, "full_name": self.full_name}
        if (method, path) == ("GET", "/repos/example/other"):
            self.reads.append(path)
            return {"visibility": self.other_visibility, "full_name": "example/other"}
        self.calls.append((method, path, payload))
        return {
            "number": 7,
            "id": 123,
            "node_id": "ISSUE",
            "body": self.body,
            **self.issues.get(path, {}),
        }

    def graphql(self, query: str, variables: cw.Json) -> cw.Json:
        if query.startswith("query"):
            self.reads.append(query)
            return {
                "data": {
                    "node": {"id": variables["project"], "public": self.project_public}
                }
            }
        self.calls.append(("graphql", query, variables))
        return ITEM


@pytest.fixture
def scans(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[tuple[str, str]]:
    seen: list[tuple[str, str]] = []
    VISIBILITIES.clear()

    def scan(
        text: str, what: str, *, root: Path, gitleaks: str, visibility: str
    ) -> None:
        assert (root, gitleaks) == (tmp_path, "gitleaks")
        VISIBILITIES.append(visibility)
        seen.append((text, what))
        if text == "refuse":
            raise cw.secret_scan.FindingRefusal(what, [(1, "test-rule")])
        if text == "unavailable":
            message = "scanner setup failed"
            raise SystemExit(message)

    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(cw, "root", lambda: tmp_path)

    def find_tool(name: str, **_kwargs: object) -> str:
        assert _kwargs == {"unwrapped": True}
        return name

    monkeypatch.setattr(cw, "find_tool", find_tool)
    monkeypatch.setattr(cw.secret_scan, "scan", scan)
    return seen


def audit(tmp_path: Path) -> list[cw.Json]:
    entries = [
        json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()
    ]
    for entry in entries:
        assert set(entry) == {"time", "verb", "repo", "number", "scan", "caller"}
        assert entry["repo"] == "example/demo"
        assert entry["number"] == 7
    return entries


def test_create_issue(scans: list[tuple[str, str]], tmp_path: Path) -> None:
    client = RecordingClient()
    ref = cw.create_issue(
        "example/demo",
        "Title\n",
        "Body\n",
        issue_type="Task",
        labels=["pm"],
        client=client,
    )
    assert ref == REF
    assert client.calls == [
        (
            "POST",
            "/repos/example/demo/issues",
            {"title": "Title\n", "body": "Body\n", "type": "Task", "labels": ["pm"]},
        )
    ]
    assert scans == [
        ("Title\n", "issue title"),
        ("Body\n", "issue body"),
        ("Task", "issue type"),
        ("pm", "issue label"),
    ]
    assert [(e["verb"], e["scan"]) for e in audit(tmp_path)] == [
        ("create_issue", "pass")
    ]


@pytest.mark.parametrize(("case", "refusal"), RECOVERY_CASES)
def test_create_recovery(case: str, refusal: str, tmp_path: Path) -> None:
    client = RecoveryClient(case)
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    error = {
        "rejected": subprocess.CalledProcessError,
        "post-error": subprocess.CalledProcessError,
        "invalid-post": cw.Refused,
    }.get(case, TimeoutError)
    with journal.request("lost"), pytest.raises(error):
        create_demo(client=client)
    receipt = journal.receipt("lost")
    assert receipt is not None
    post: cw.Json = {
        "title": "Title",
        "body": f"Body\n\n<!-- tbhbdev-issue:{receipt.opaque_marker} -->",
        "type": "Task",
        "labels": [],
    }
    assert client.posts == [post]
    journal = cw.issue_journal.IssueJournal(root=journal.root)
    with journal.request("lost"):
        if refusal:
            with pytest.raises(cw.Refused, match=refusal):
                create_demo(client=client)
        else:
            assert create_demo(client=client) == REF
            assert create_demo(client=client) == REF
    receipt = journal.receipt("lost")
    assert receipt is not None
    assert receipt.issue_id == (None if refusal else REF.issue_id)
    assert client.cursors == [None, "next"]
    assert client.posts == [post] * (2 if case == "rejected" else 1)


@pytest.mark.parametrize("save", [False, True])
def test_create_refuses_conflicting_receipt(
    *, save: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    client = RecordingClient()

    def conflict(
        receipt: cw.issue_journal.IssueReceipt, _step: str = "", _issue_id: str = ""
    ) -> cw.issue_journal.IssueReceipt:
        return replace(
            receipt, issue_id="example/other#7", completed_steps=("create_issue",)
        )

    with journal.request("lost"):
        if save:
            create_demo(client=client)
            receipt = journal.receipt("lost")
            assert receipt is not None
            monkeypatch.setattr(
                journal, "reserve", Mock(return_value=conflict(receipt))
            )
        else:
            monkeypatch.setattr(journal, "advance", conflict)
        message = "conflicting reserved issue ID" if save else "could not confirm"
        with pytest.raises(cw.issue_journal.JournalConflict, match=message):
            create_demo(client=client)
    assert [entry[0] for entry in client.calls] == ["POST"]


def test_project(tmp_path: Path) -> None:
    client = RecordingClient()
    value: cw.Json = {"singleSelectOptionId": "OPTION"}
    create_demo(project="PROJECT", fields={"FIELD": value}, client=client)
    variables = {"project": "PROJECT", "item": "ITEM", "field": "FIELD", "value": value}
    assert client.calls[1:] == [
        ("GET", REF.path, None),
        ("graphql", cw.ADD_ITEM, {"project": "PROJECT", "content": "ISSUE"}),
        ("graphql", cw.SET_FIELD, variables),
    ]
    assert [e["verb"] for e in audit(tmp_path)] == [
        "create_issue",
        "add_to_project",
        "set_project_field",
    ]
    cw.add_to_project(REF, "PROJECT", client=client)
    assert len(client.calls) == 6


def test_add_comment(scans: list[tuple[str, str]], tmp_path: Path) -> None:
    client = RecordingClient()
    text = "Exact\ncomment with example/other#9"
    cw.add_comment(REF, text, client=client)
    assert scans == [(text, "issue comment")]
    assert client.calls == [("POST", f"{REF.path}/comments", {"body": text})]
    assert audit(tmp_path)[0]["scan"] == "pass"


@pytest.mark.parametrize("reason", ["completed", "not-planned", "duplicate"])
@pytest.mark.parametrize("comment", [None, "Done\n"])
def test_close_issue(reason: str, comment: str | None, tmp_path: Path) -> None:
    box = "x" if reason == "completed" else " "
    client = RecordingClient(body=f"## Acceptance criteria\n- [{box}] Show preview")
    cw.close_issue(REF, reason, comment=comment, client=client)
    expected: list[Call] = [("GET", REF.path, None)] if reason == "completed" else []
    if comment is not None:
        expected.append(("POST", f"{REF.path}/comments", {"body": comment}))
    payload = {"state": "closed", "state_reason": reason.replace("-", "_")}
    assert client.calls == [
        *expected,
        ("PATCH", REF.path, payload),
    ]
    assert audit(tmp_path)[-1]["verb"] == "close_issue"


JOURNALED_WRITES: dict[str, Callable[[cw.Client, str], object]] = {
    "comment": lambda c, text: cw.add_comment(REF, text, client=c),
    "close": lambda c, text: cw.close_issue(REF, "completed", comment=text, client=c),
    "project": lambda c, text: cw.add_to_project(
        REF, "P", {"F1": {"text": "one"}, "F2": {"text": text}}, client=c
    ),
}


@pytest.mark.parametrize(
    ("kind", "interrupt_after"),
    [
        ("comment", 1),
        ("close", 1),
        ("project", 1),
        ("project", 2),
        (cw.link_sub_issue, 1),
        (cw.unlink_sub_issue, 1),
        (cw.link_dependency, 1),
        (cw.unlink_dependency, 1),
    ],
)
def test_journal_retries_only_pending_writes(
    kind: str | RelationshipWrite,
    interrupt_after: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def write(client: RecordingClient, text: str) -> object:
        if isinstance(kind, str):
            return JOURNALED_WRITES[kind](client, text)
        return kind(REF, CHILD if text == "Done" else REF, client=client)

    baseline = RecordingClient(visibility="public")
    client = RecordingClient(visibility="public")
    write(baseline, "Done")
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def interrupt(
        receipt: cw.issue_journal.IssueReceipt,
        step: str,
        issue_id: str,
        *,
        data: dict[str, int | str] | None = None,
    ) -> cw.issue_journal.IssueReceipt:
        receipt = advance(receipt, step, issue_id, data=data)
        if len(receipt.completed_steps) == interrupt_after:
            message = "interrupted after recording progress"
            raise RuntimeError(message)
        return receipt

    monkeypatch.setattr(journal, "advance", interrupt)
    with (
        journal.request("original", expected_revision=0),
        pytest.raises(RuntimeError, match="interrupted"),
    ):
        write(client, "Done")
    if not isinstance(kind, str):
        assert client.calls == baseline.calls[:-1]
    client.issues[CHILD.path] = {"id": 456}
    journal = cw.issue_journal.IssueJournal(root=journal.root)
    with journal.request("original", expected_revision=0):
        write(client, "Done")
        write(client, "Done")
    assert client.calls == baseline.calls
    receipt = journal.receipt("original")
    assert receipt is not None
    assert (receipt.status, receipt.revisions["current"]) == ("completed", 1)
    if not isinstance(kind, str):
        assert receipt.data["github_id"] == 123
        assert client.reads == baseline.reads

    conflict = cw.issue_journal.JournalConflict
    refused = RecordingClient()
    with journal.request("original"), pytest.raises(conflict, match="different input"):
        write(refused, "Changed")
    with (
        journal.request("racing", expected_revision=0),
        pytest.raises(conflict, match="revision conflict"),
    ):
        write(refused, "Done")
    assert refused.calls == refused.reads == []


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    ("body", "comment", "message"),
    [
        (
            "## Acceptance\n- [x] Open report\n## Acceptance\n- [ ] Show preview",
            "Done",
            r"blocks\.acceptance-2: Acceptance boxes are unchecked",
        ),
        ("## Verification\n- [ ] Show preview", "refuse", "rule test-rule on line 1"),
    ],
)
def test_close_refused(
    body: str, comment: str, message: str, dry_run: bool, tmp_path: Path
) -> None:
    client = RecordingClient(body=body)
    with pytest.raises(cw.Refused, match=message):
        cw.close_issue(
            REF, "completed", comment=comment, client=client, dry_run=dry_run
        )
    assert client.calls == [("GET", REF.path, None)]
    assert not (tmp_path / "audit.jsonl").exists()


class RelationshipWrite(Protocol):
    def __call__(
        self,
        first: cw.IssueRef,
        second: cw.IssueRef,
        /,
        *,
        client: cw.Client,
        caller: str = "tbhbdev",
        dry_run: bool = False,
    ) -> cw.Json | None: ...


@pytest.mark.parametrize(
    "case",
    [
        (
            cw.unlink_sub_issue,
            "unlink_sub_issue",
            {"sub_issue_id": 123},
            ("DELETE", f"{REF.path}/sub_issue", {"sub_issue_id": 123}),
        ),
        (
            cw.link_dependency,
            "link_dependency",
            {"issue_id": 123},
            ("POST", f"{REF.path}/dependencies/blocked_by", {"issue_id": 123}),
        ),
        (
            cw.unlink_dependency,
            "unlink_dependency",
            {"issue_id": 123},
            ("DELETE", f"{REF.path}/dependencies/blocked_by/123", None),
        ),
    ],
)
def test_relationship_write(
    case: tuple[RelationshipWrite, str, cw.Json, Call], tmp_path: Path
) -> None:
    write, verb, preview, expected = case
    client = RecordingClient()
    assert write(REF, CHILD, client=client, caller="import", dry_run=True) == preview
    assert client.calls == [("GET", CHILD.path, None)]
    assert not (tmp_path / "audit.jsonl").exists()

    assert write(REF, CHILD, client=client) is None
    assert client.calls[1:] == [("GET", CHILD.path, None), expected]
    (entry,) = audit(tmp_path)
    assert entry["verb"] == verb
    assert (entry["caller"], entry["scan"]) == ("tbhbdev", "not-needed")


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    "case",
    [
        (
            ["link-sub", "example/demo#7", "example/other#9"],
            ("POST", "/sub_issues", {"sub_issue_id": 123}),
            "example/other",
            {"sub_issue_id": 123},
            0,
        ),
        (
            ["unlink-sub", "#7", "example/other#9"],
            ("DELETE", "/sub_issue", {"sub_issue_id": 123}),
            "example/other",
            {"sub_issue_id": 123},
            1,
        ),
        (
            ["block", "example/demo#7", "--by", "#9"],
            ("POST", "/dependencies/blocked_by", {"issue_id": 123}),
            "example/demo",
            {"issue_id": 123},
            1,
        ),
        (
            ["unblock", "example/demo#7", "--blocked-by", "example/other#9"],
            ("DELETE", "/dependencies/blocked_by/123", None),
            "example/other",
            {"issue_id": 123},
            0,
        ),
        (
            ["unblock", "#9", "--blocking", "#7"],
            ("DELETE", "/dependencies/blocked_by/123", None),
            "example/demo",
            {"issue_id": 123},
            1,
        ),
    ],
)
def test_alpha_issue_relationship(
    case: tuple[list[str], Call, str, cw.Json, int],
    dry_run: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    argv, write, lookup_repo, preview, origin_calls = case
    client = RecordingClient(visibility="public")
    lookups: list[str] = []

    def origin() -> str:
        lookups.append("example/demo")
        return "example/demo"

    def client_factory() -> RecordingClient:
        return client

    monkeypatch.setattr(pr_repository, "origin_repository", origin)
    monkeypatch.setattr(cw, "GhClient", client_factory)
    cmd = ["issue", *argv]
    if dry_run:
        cmd.append("--dry-run")
    assert close_main(cmd, prog="tbhbdev issue") == 0
    assert len(lookups) == origin_calls
    reads: list[Call] = [("GET", f"/repos/{lookup_repo}/issues/9", None)]
    if argv[0] == "link-sub":
        reads.append(("GET", REF.path, None))
        assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    else:
        assert client.reads == []
    output = capsys.readouterr()
    assert output.err == ""
    if dry_run:
        assert json.loads(output.out) == preview
        assert client.calls == reads
        assert not (tmp_path / "audit.jsonl").exists()
    else:
        method, suffix, body = write
        assert client.calls == [*reads, (method, f"{REF.path}{suffix}", body)]
        assert output.out == ""
        (entry,) = audit(tmp_path)
        assert entry["caller"] == "tbhbdev issue"


def test_alpha_issue_relationship_reports_api_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    def fail(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert argv == ["gh", "api", "--method", "GET", "/repos/example/other/issues/9"]
        raise subprocess.CalledProcessError(4, argv, stderr="issue missing\n")

    monkeypatch.setattr(cw.subprocess, "run", fail)
    args = ["issue", "block", "example/demo#7", "--by", "example/other#9"]
    assert close_main(args, prog="tbhbdev issue") == 4
    assert capsys.readouterr() == ("", "issue missing\n")
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("ref", ["7", "#0", "#-7", "#²", "bad#7", "example/..#7"])
def test_alpha_issue_relationship_rejects_bad_refs(
    ref: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc:
        close_main(["issue", "link-sub", ref, "#9"], prog="tbhbdev issue")
    assert exc.value.code == 2
    assert capsys.readouterr().err.endswith(": expected owner/repo#N or #N\n")


@pytest.mark.parametrize("direction", [(), ("--by", "#9", "--blocking", "#8")])
def test_alpha_issue_relationship_requires_one_direction(
    direction: tuple[str, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc:
        close_main(["issue", "block", "#7", *direction], prog="tbhbdev issue")
    assert exc.value.code == 2
    assert "--blocking" in capsys.readouterr().err


@pytest.mark.parametrize("caller", ["tbhbdev", "pm"])
def test_audit_caller(caller: str, tmp_path: Path) -> None:
    client = RecordingClient()
    fields: dict[str, cw.Json] = {"FIELD": {"text": "value"}}
    create_demo(project="PROJECT", fields=fields, client=client, caller=caller)
    cw.add_comment(REF, "Comment", client=client, caller=caller)
    cw.close_issue(REF, "completed", comment="Done", client=client, caller=caller)
    cw.link_sub_issue(REF, REF, client=client, caller=caller)
    assert len(audit(tmp_path)) == 7
    assert {entry["caller"] for entry in audit(tmp_path)} == {caller}


@pytest.mark.parametrize("comment", [None, "Done"])
def test_dry_run_text(comment: str | None, tmp_path: Path) -> None:
    client = RecordingClient()
    assert create_demo(client=client, dry_run=True) == {
        "title": "Title",
        "body": "Body",
        "type": "Task",
        "labels": [],
    }
    assert cw.add_comment(REF, "Comment", client=client, dry_run=True) == {
        "body": "Comment"
    }
    payload: cw.Json = {"state": "closed", "state_reason": "completed"}
    expected = {"comment": {"body": comment}, "issue": payload} if comment else payload
    preview = cw.close_issue(
        REF, "completed", comment=comment, client=client, dry_run=True
    )
    assert preview == expected
    assert client.calls == [("GET", REF.path, None)]
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("fields", [None, {"FIELD": {"text": "Reports/sample.md"}}])
def test_dry_run_ids(fields: dict[str, cw.Json] | None, tmp_path: Path) -> None:
    client = RecordingClient(project_public=False)
    project: cw.Json = {
        "add_item": {
            "query": cw.ADD_ITEM,
            "variables": {"project": "PROJECT", "content": "ISSUE"},
        },
        "set_fields": [
            {
                "query": cw.SET_FIELD,
                "variables": {
                    "project": "PROJECT",
                    "item": "<created-project-item-id>",
                    "field": "FIELD",
                    "value": fields["FIELD"],
                },
            }
        ]
        if fields
        else [],
    }
    preview = cw.add_to_project(REF, "PROJECT", fields, client=client, dry_run=True)
    assert preview == project
    created = create_demo(project="PROJECT", fields=fields, client=client, dry_run=True)
    variables = {"project": "PROJECT", "content": "<created-issue-node-id>"}
    project["add_item"] = {"query": cw.ADD_ITEM, "variables": variables}
    assert created == {
        "issue": {"title": "Title", "body": "Body", "type": "Task", "labels": []},
        "project": project,
    }
    assert cw.link_sub_issue(REF, REF, client=client, dry_run=True) == {
        "sub_issue_id": 123
    }
    assert client.calls == [("GET", REF.path, None)] * 3
    assert not (tmp_path / "audit.jsonl").exists()


TEXT_WRITES: list[Callable[[cw.Client, bool, str], object]] = [
    lambda c, dry, text: cw.create_issue(
        "example/demo", text, "body", issue_type="Task", client=c, dry_run=dry
    ),
    lambda c, dry, text: cw.create_issue(
        "example/demo", "Title", text, issue_type="Task", client=c, dry_run=dry
    ),
    lambda c, dry, text: cw.create_issue(
        "example/demo",
        "Title",
        "body",
        issue_type="Task",
        client=c,
        dry_run=dry,
        labels=[text],
    ),
    lambda c, dry, text: cw.add_comment(REF, text, client=c, dry_run=dry),
    lambda c, dry, text: cw.close_issue(
        REF, "not-planned", comment=text, client=c, dry_run=dry
    ),
]


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("write", TEXT_WRITES)
@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("refuse", "test-rule on line 1"),
        ("unavailable", "cannot scan"),
        ("Decisions/sample.md", "private path"),
        ("See [the record](../Reports/sample.md)", "private path"),
        ("./Designs/sample.md", "private path"),
        ("See [the record](Plans%2Fsample.md)", "private path"),
        ("Issues/sample.md", "private path"),
        ("~/.local/share/mise/installs/example", "private path"),
        ("See [.bazel_env](.bazel_env/bin/example)", "private path"),
        ("example/other#9", "repository reference"),
        ("https://github.com/example/other/actions/runs/9", "repository reference"),
    ],
)
def test_refused_sends_nothing(
    write: Callable[[cw.Client, bool, str], object],
    dry_run: bool,
    tmp_path: Path,
    text: str,
    reason: str,
) -> None:
    client = RecordingClient(visibility="public", other_visibility="private")
    with pytest.raises(cw.Refused, match=reason) as refusal:
        write(client, dry_run, text)
    assert text not in str(refusal.value)
    assert client.calls == []
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize(
    ("reported", "full_name", "passed"),
    [
        ("private", "example/demo", "PRIVATE"),
        ("private", "Example/Demo", None),
        ("private", "example/dem\u0131", None),
        ("private", "example/other", None),
        ("private", "", None),
        ("PRIVATE", "example/demo", None),
        ("private".replace("i", "\u0131"), "example/demo", None),
        ("public", "example/demo", "PUBLIC"),
        ("internal", "example/demo", "INTERNAL"),
        ("", "example/demo", None),
    ],
)
def test_writes_scan_with_the_repository_visibility(
    reported: str, full_name: str, passed: str | None
) -> None:
    client = RecordingClient(visibility=reported, full_name=full_name)
    if passed is None:
        for write in (create_demo, partial(cw.add_comment, REF, "Comment")):
            with pytest.raises(cw.Refused, match="visibility"):
                write(client=client)
        assert client.calls == []
        assert VISIBILITIES == []
    else:
        create_demo(client=client)
        cw.add_comment(REF, "Comment", client=client)
        assert set(VISIBILITIES) == {passed}
    assert client.reads == ["/repos/example/demo"] * 2


def test_private_rendered_note_omits_origin_and_scans_final_text(
    scans: list[tuple[str, str]],
) -> None:
    client = RecordingClient()
    rendered = "---\nstatus: active\n---\n\nSee [the record](./Reports/sample.md).\n"
    draft = rendered.replace(
        "status: active\n", "origin:\n  path: source.md\nstatus: active\n"
    )
    assert cw.add_comment(REF, draft, client=client, dry_run=True) == {"body": rendered}
    assert scans == [(rendered, "issue comment")]
    assert VISIBILITIES == ["PRIVATE"]
    assert client.calls == []


@pytest.mark.parametrize(
    ("public", "evidence", "reason"),
    [
        (True, "Reports/sample.md", "private path"),
        (False, "refuse", "test-rule"),
        (None, "A work note", "visibility"),
    ],
)
def test_project_evidence_refusals_precede_issue_creation(
    public: bool | None, evidence: str, reason: str, tmp_path: Path
) -> None:
    client = RecordingClient(project_public=public)
    fields: dict[str, cw.Json] = {"FIELD": {"text": evidence}}
    with pytest.raises(cw.Refused, match=reason):
        create_demo(project="PROJECT", fields=fields, client=client)
    assert client.calls == []
    with pytest.raises(cw.Refused, match=reason):
        cw.add_to_project(REF, "PROJECT", fields, client=client)
    assert client.calls == []
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("dry_run", [False, True])
def test_create_issue_refuses_tbhbdev_repo(
    dry_run: bool,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = RecordingClient()
    with pytest.raises(cw.Refused, match="vault"):
        cw.create_issue(
            "tbhb-dev/tbhbdev",
            "Title",
            "Body",
            issue_type="Task",
            client=client,
            dry_run=dry_run,
        )
    assert client.calls == []
    assert client.reads == []
    assert not (tmp_path / "audit.jsonl").exists()

    def _trailer(_env: object) -> str:
        return "LLM"

    body = tmp_path / "body.md"
    body.write_text("Body\n", encoding="utf-8")
    monkeypatch.setattr(cw, "GhClient", lambda: client)
    monkeypatch.setattr("tbhbdev.pull_request.close.trailer", _trailer)
    cmd = [
        "issue",
        "create",
        "--repo",
        "tbhb-dev/tbhbdev",
        "--type",
        "Research",
        "--title",
        "Title",
        "--body-file",
        str(body),
    ]
    if dry_run:
        cmd.append("--dry-run")
    assert close_main(cmd, prog="tbhbdev issue") != 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "vault" in captured.err
    assert client.calls == []
    assert client.reads == []
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize(
    "case",
    [
        ("public", "private", "Initiative", "Epic"),
        ("private", "private", "Epic", "Feature"),
        ("private", "private", "Epic", "Research"),
        ("public", "public", "Incident", "Task"),
        ("private", "public", "Feature", "Task"),
        ("private", "public", "Feature", "Defect"),
        ("private", "public", "Feature", "Chore"),
        ("private", "public", "Feature", "Spike"),
    ],
)
def test_link_sub_issue(case: tuple[str, str, str, str], tmp_path: Path) -> None:
    parent_vis, child_vis, parent_type, child_type = case
    client = RecordingClient(
        visibility=parent_vis,
        other_visibility=child_vis,
        issues={
            REF.path: {"id": 456, "type": {"name": parent_type}},
            CHILD.path: {"type": {"name": child_type}},
        },
    )
    assert ir.link_sub_issue(REF, CHILD, client=client) is None
    assert client.calls == [
        ("GET", CHILD.path, None),
        ("GET", REF.path, None),
        ("POST", f"{REF.path}/sub_issues", {"sub_issue_id": 123}),
    ]
    assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    (entry,) = audit(tmp_path)
    assert (entry["verb"], entry["scan"], entry["caller"]) == (
        "link_sub_issue",
        "not-needed",
        "tbhbdev",
    )


def test_link_sub_issue_reuses_same_repo_visibility(tmp_path: Path) -> None:
    child = cw.IssueRef("example", "demo", 9)
    client = RecordingClient(issues={child.path: {"type": {"name": "Epic"}}})
    assert ir.link_sub_issue(REF, child, client=client, dry_run=True) == {
        "sub_issue_id": 123
    }
    assert client.calls == [("GET", child.path, None), ("GET", REF.path, None)]
    assert client.reads == ["/repos/example/demo"]
    assert not (tmp_path / "audit.jsonl").exists()


TASK = {"type": {"name": "Task"}}


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    ("parent", "child", "reason"),
    [
        (
            {"type": {"name": "Feature"}},
            {"type": {"name": child_type}},
            "Research can only have an Epic parent"
            if child_type == "Research"
            else f"a private parent cannot have a public {child_type} child",
        )
        for child_type in ("Initiative", "Epic", "Feature", "Research")
    ]
    + [
        ({"type": {"name": kind}}, TASK, f"a Task cannot have a parent of type {kind}")
        for kind in ("Initiative", "Epic", "Task")
    ]
    + [
        (
            {"type": {"name": "Feature"}},
            child,
            "a public child of a private parent must have a recognized issue type",
        )
        for child in (
            {"title": "Child"},
            {"type": {"name": "Other"}},
            {"type": None, "title": "Child"},
        )
    ]
    + [
        (parent, TASK, "only a private Feature can have a public leaf child")
        for parent in (
            {"type": {"name": "Chore"}},
            {"title": "Parent"},
            {"type": "Feature"},
            {"type": {"id": 456}},
            {"type": {"name": ["Feature"]}},
        )
    ],
)
def test_link_sub_issue_refuses_visibility(
    parent: cw.Json, child: cw.Json, reason: str, dry_run: bool, tmp_path: Path
) -> None:
    client = RecordingClient(issues={REF.path: parent, CHILD.path: child})
    with pytest.raises(cw.Refused) as exc:
        ir.link_sub_issue(REF, CHILD, client=client, dry_run=dry_run)
    assert str(exc.value) == (
        f"Cannot link example/other#9 under example/demo#7: {reason}"
    )
    assert client.calls == [("GET", CHILD.path, None), ("GET", REF.path, None)]
    assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    assert not (tmp_path / "audit.jsonl").exists()


@dataclass
class TransitionClient(RecordingClient):
    org_fields: list[cw.Json] = field(
        default_factory=lambda: [
            {
                "id": "FIELD_WS",
                "name": "Work status",
                "dataType": "SINGLE_SELECT",
                "options": [
                    {"id": "OPT_BACKLOG", "name": "Backlog"},
                    {"id": "OPT_TODO", "name": "Todo"},
                    {"id": "OPT_PROGRESS", "name": "In progress"},
                    {"id": "OPT_REVIEW", "name": "In review"},
                ],
            }
        ]
    )
    field_values: list[cw.Json] = field(default_factory=list)
    pulls: dict[str, cw.Json] = field(default_factory=dict)
    comments: list[cw.Json] = field(default_factory=list)

    @override
    def rest(self, method: str, path: str, payload: cw.Json | None = None) -> cw.Json:
        if method == "GET" and path.startswith("/repos/") and "/pulls/" in path:
            self.reads.append(path)
            return self.pulls[path]
        if method == "GET" and "/comments" in path:
            self.reads.append(path)
            return cast("cw.Json", cast("object", list(self.comments)))
        result = super().rest(method, path, payload)
        if method == "POST" and path.endswith("/comments") and payload is not None:
            self.comments.append({"id": 900 + len(self.comments), **payload})
        return result

    @override
    def graphql(self, query: str, variables: cw.Json) -> cw.Json:
        if "issueFields(" in query:
            self.reads.append("ORG_FIELDS")
            return {
                "data": {"organization": {"issueFields": {"nodes": self.org_fields}}}
            }
        if "issueFieldValues(" in query:
            self.reads.append("ISSUE_FIELD_VALUES")
            return {
                "data": {
                    "repository": {
                        "issue": {"issueFieldValues": {"nodes": self.field_values}}
                    }
                }
            }
        self.calls.append(("graphql", query, variables))
        return {"data": {"setIssueFieldValue": {"issue": {"id": "ISSUE"}}}}


def test_move_issue_updates_status_and_retries_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TransitionClient(
        issues={
            REF.path: {"state": "open", "node_id": "ISSUE", "type": {"name": "Task"}}
        },
        field_values=[{"selected": "Ready", "field": {"name": "Readiness"}}],
    )
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def interrupt(
        receipt: cw.issue_journal.IssueReceipt,
        step: str,
        issue_id: str,
        *,
        data: dict[str, int | str] | None = None,
    ) -> cw.issue_journal.IssueReceipt:
        receipt = advance(receipt, step, issue_id, data=data)
        if step == "set_work_status":
            msg = "interrupted"
            raise RuntimeError(msg)
        return receipt

    monkeypatch.setattr(journal, "advance", interrupt)
    with journal.request("move-1", expected_revision=0), pytest.raises(RuntimeError):
        cw.move_issue(
            REF, "Todo", "Ready for work", actor="Generated-by: agent", client=client
        )
    assert len(client.comments) == 0

    monkeypatch.setattr(journal, "advance", advance)
    with journal.request("move-1", expected_revision=0):
        result = cw.move_issue(
            REF, "Todo", "Ready for work", actor="Generated-by: agent", client=client
        )
    assert result["work_status"] == "Todo"
    assert len(client.comments) == 1
    assert "Work status: Todo" in str(client.comments[0]["body"])
    receipt = journal.receipt("move-1")
    assert receipt is not None
    assert receipt.completed_steps == ("set_work_status", "add_comment")
    assert receipt.status == "completed"


def test_move_issue_recovers_posted_comment_without_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TransitionClient(
        issues={
            REF.path: {"state": "open", "node_id": "ISSUE", "type": {"name": "Task"}}
        }
    )
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def interrupt(
        receipt: cw.issue_journal.IssueReceipt,
        step: str,
        issue_id: str,
        *,
        data: dict[str, int | str] | None = None,
    ) -> cw.issue_journal.IssueReceipt:
        if step == "add_comment":
            msg = "crash after post"
            raise RuntimeError(msg)
        return advance(receipt, step, issue_id, data=data)

    monkeypatch.setattr(journal, "advance", interrupt)
    with journal.request("move-2", expected_revision=0), pytest.raises(RuntimeError):
        cw.move_issue(
            REF, "Backlog", "Parked", actor="Generated-by: agent", client=client
        )
    assert len(client.comments) == 1

    monkeypatch.setattr(journal, "advance", advance)
    with journal.request("move-2", expected_revision=0):
        cw.move_issue(
            REF, "Backlog", "Parked", actor="Generated-by: agent", client=client
        )
    assert len(client.comments) == 1


def test_reopen_issue_restores_open_work_status(tmp_path: Path) -> None:
    client = TransitionClient(
        issues={
            REF.path: {"state": "closed", "node_id": "ISSUE", "type": {"name": "Task"}}
        }
    )
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    with journal.request("reopen-1", expected_revision=0):
        result = cw.reopen_issue(
            REF, status="Backlog", actor="Closed-by: worker/wf-1", client=client
        )
    assert result == {
        "dry_run": False,
        "issue": REF.issue_id,
        "state": "open",
        "work_status": "Backlog",
    }
    assert (
        "PATCH",
        REF.path,
        {"state": "open", "state_reason": "reopened"},
    ) in client.calls
    assert len(client.comments) == 1
    receipt = journal.receipt("reopen-1")
    assert receipt is not None
    assert receipt.completed_steps == ("reopen_issue", "set_work_status", "add_comment")


def test_transition_close_completed_requires_merged_pr_and_closer(
    tmp_path: Path,
) -> None:
    unmerged = TransitionClient(
        issues={
            REF.path: {
                "state": "open",
                "node_id": "ISSUE",
                "type": {"name": "Task"},
                "body": "## Acceptance\n- [x] Done",
            }
        },
        pulls={
            "/repos/example/demo/pulls/12": {
                "state": "closed",
                "merged": False,
                "merged_by": None,
            }
        },
    )
    with pytest.raises(cw.Refused, match="not merged"):
        cw.transition_close_issue(
            REF,
            "completed",
            merged_pr="example/demo#12",
            actor="Generated-by: a",
            client=unmerged,
        )
    assert not [c for c in unmerged.calls if c[0] == "PATCH"]

    no_closer = TransitionClient(
        issues=unmerged.issues,
        pulls={
            "/repos/example/demo/pulls/12": {
                "state": "closed",
                "merged": True,
                "merged_by": None,
            }
        },
    )
    with pytest.raises(cw.Refused, match="merged closer"):
        cw.transition_close_issue(
            REF,
            "completed",
            merged_pr="example/demo#12",
            actor="Generated-by: a",
            client=no_closer,
        )

    merged = TransitionClient(
        issues=unmerged.issues,
        pulls={
            "/repos/example/demo/pulls/12": {
                "state": "closed",
                "merged": True,
                "merged_by": {"login": "tbhb"},
                "merge_commit_sha": "abc1234",
            }
        },
    )
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    with journal.request("close-1", expected_revision=0):
        res = cw.transition_close_issue(
            REF,
            "completed",
            merged_pr="example/demo#12",
            actor="Generated-by: a",
            client=merged,
        )
    assert res["category"] == "completed"
    assert res["work_status"] is None
    assert (
        "PATCH",
        REF.path,
        {"state": "closed", "state_reason": "completed"},
    ) in merged.calls
    assert len(merged.comments) == 1
    assert "tbhb" in str(merged.comments[0]["body"])


def test_transition_close_superseded_and_duplicate(tmp_path: Path) -> None:
    client = TransitionClient(
        issues={
            REF.path: {"state": "open", "node_id": "ISSUE", "type": {"name": "Task"}},
            "/repos/example/demo/issues/8": {"state": "open", "number": 8, "id": 888},
        }
    )
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    with journal.request("close-sup"):
        sup = cw.transition_close_issue(
            REF,
            "superseded",
            comment="Superseded by #8",
            actor="Generated-by: a",
            client=client,
        )
    assert sup["category"] == "superseded"
    assert sup["state_reason"] == "not_planned"
    assert (
        "PATCH",
        REF.path,
        {"state": "closed", "state_reason": "not_planned"},
    ) in client.calls

    with pytest.raises(cw.Refused, match="surviving issue"):
        cw.transition_close_issue(
            REF, "duplicate", actor="Generated-by: a", client=client
        )

    with journal.request("close-dup"):
        dup = cw.transition_close_issue(
            REF, "duplicate", duplicate_of="#8", actor="Generated-by: a", client=client
        )
    assert dup["category"] == "duplicate"
    assert dup["state_reason"] == "duplicate"
    assert "example/demo#8" in str(client.comments[-1]["body"])
