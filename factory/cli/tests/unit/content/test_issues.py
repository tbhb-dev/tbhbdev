import json
import subprocess
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Protocol, cast, override
from unittest.mock import Mock
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest

from tbhbdev.content import issue_client
from tbhbdev.content import issues as cw
from tbhbdev.content.issue import plan_members as pm
from tbhbdev.content.issue import relationships as ir
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request.close import main as close_main
from tbhbdev.support.json import Json
from tbhbdev.testing.fakes.issue_create_cases import RECOVERY_CASES, RecoveryClient
from tbhbdev.testing.fakes.native_status import NativeStatusClient
from tbhbdev.testing.files import read_jsonl

pytestmark = pytest.mark.usefixtures("scans")

type Call = tuple[str, str, Json | None]
REF = cw.IssueRef("example", "demo", 7)
CHILD = cw.IssueRef("example", "other", 9)
BLOCKED_BY = "/dependencies/blocked_by?per_page=100"
VISIBILITIES: list[str] = []
ITEM: Json = {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}}
create_demo = partial(
    cw.create_issue, "example/demo", "Title", "Body", issue_type="Task"
)


@dataclass
class RecordingClient(NativeStatusClient):
    calls: list[Call] = field(default_factory=list)
    body: str | None = None
    visibility: str = "private"
    full_name: str = "example/demo"
    reads: list[str] = field(default_factory=list)
    other_visibility: str = "public"
    project_public: bool | None = True
    issues: dict[str, Json] = field(default_factory=dict)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if (method, path) == ("GET", "/repos/example/demo"):
            self.reads.append(path)
            return {"visibility": self.visibility, "full_name": self.full_name}
        if (method, path) == ("GET", "/repos/example/other"):
            self.reads.append(path)
            return {"visibility": self.other_visibility, "full_name": "example/other"}
        self.calls.append((method, path, payload))
        if (
            method == "PATCH"
            and isinstance(payload, dict)
            and "state_reason" in payload
        ):
            self.state_reason = str(payload["state_reason"]).upper()
        if path.endswith(BLOCKED_BY):
            return cast("Json", cast("object", []))
        return {
            "number": 7,
            "id": 456 if path == REF.path else 123,
            "node_id": "ISSUE",
            "url": f"https://api.github.com{path}",
            "body": self.body,
            **self.issues.get(path, {}),
        }

    @override
    def other_graphql(self, query: str, variables: Json) -> Json:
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

    monkeypatch.setattr(cw, "git", Mock(return_value=(0, str(tmp_path))))

    def resolve(name: str, top: Path, **_kwargs: object) -> str:
        assert (top, _kwargs) == (tmp_path, {"unwrapped": True})
        return name

    monkeypatch.setattr(cw, "resolve", resolve)
    monkeypatch.setattr(cw.secret_scan, "scan", scan)
    return seen


def audit(tmp_path: Path) -> list[Json]:
    entries = read_jsonl(tmp_path / "audit.jsonl")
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
    post: Json = {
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
    value: Json = {"singleSelectOptionId": "OPTION"}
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
        ("GET", REF.path, None),
        ("GET", REF.path, None),
    ]
    assert audit(tmp_path)[-2]["verb"] == "close_issue"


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
    # A replayed close repeats only the read that looks for ancestors to roll up.
    replayed: list[Call] = [("GET", REF.path, None)] if kind == "close" else []
    assert client.calls == [*baseline.calls, *replayed]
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
    ) -> Json | None: ...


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
    case: tuple[RelationshipWrite, str, Json, Call], tmp_path: Path
) -> None:
    write, verb, preview, expected = case
    client = RecordingClient()
    reads: list[Call] = [("GET", CHILD.path, None)]
    if verb == "link_dependency":
        reads = [
            ("GET", REF.path, None),
            *reads,
            ("GET", CHILD.path + BLOCKED_BY, None),
        ]
    assert write(REF, CHILD, client=client, caller="import", dry_run=True) == preview
    assert client.calls == reads
    assert not (tmp_path / "audit.jsonl").exists()

    assert write(REF, CHILD, client=client) is None
    assert client.calls == [*reads, *reads, expected]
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
def test_issue_relationship(
    case: tuple[list[str], Call, str, Json, int],
    dry_run: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    argv, write, lookup_repo, preview, origin_calls = case
    client = RecordingClient(visibility="public")
    origin = Mock(return_value="example/demo")

    def client_factory() -> RecordingClient:
        return client

    monkeypatch.setattr(pr_repository, "origin_repository", origin)
    monkeypatch.setattr(cw, "GitHubClient", client_factory)
    cmd = ["issue", *argv]
    if dry_run:
        cmd.append("--dry-run")
    assert close_main(cmd, prog="tbhbdev issue") == 0
    assert origin.call_count == origin_calls
    reads: list[Call] = [("GET", f"/repos/{lookup_repo}/issues/9", None)]
    if argv[0] in ("link-sub", "block"):
        reads.insert(0, ("GET", REF.path, None))
    if argv[0] == "link-sub":
        assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    else:
        assert client.reads == []
    if argv[0] == "block":
        reads.append(("GET", f"/repos/{lookup_repo}/issues/9{BLOCKED_BY}", None))
    output = capsys.readouterr()
    assert output.err == ""
    if dry_run:
        assert json.loads(output.out) == preview
        assert client.calls == reads
        assert not (tmp_path / "audit.jsonl").exists()
    else:
        method, suffix, body = write
        assert client.calls == [*reads, (method, f"{REF.path}{suffix}", body)]
        assert json.loads(output.out)["receipt"]["status"] == "completed"
        (entry,) = audit(tmp_path)
        assert entry["caller"] == "tbhbdev issue"


@pytest.mark.parametrize("caller", ["tbhbdev", "pm"])
def test_audit_caller(caller: str, tmp_path: Path) -> None:
    client = RecordingClient(other_visibility="private")
    fields: dict[str, Json] = {"FIELD": {"text": "value"}}
    create_demo(project="PROJECT", fields=fields, client=client, caller=caller)
    cw.add_comment(REF, "Comment", client=client, caller=caller)
    cw.close_issue(REF, "completed", comment="Done", client=client, caller=caller)
    cw.link_sub_issue(REF, CHILD, client=client, caller=caller)
    assert len(audit(tmp_path)) == 8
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
    payload: Json = {"state": "closed", "state_reason": "completed"}
    expected = {"comment": {"body": comment}, "issue": payload} if comment else payload
    preview = cw.close_issue(
        REF, "completed", comment=comment, client=client, dry_run=True
    )
    assert preview == expected
    assert client.calls == [("GET", REF.path, None)]
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("fields", [None, {"FIELD": {"text": "Reports/sample.md"}}])
def test_dry_run_ids(fields: dict[str, Json] | None, tmp_path: Path) -> None:
    client = RecordingClient(project_public=False, other_visibility="private")
    project: Json = {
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
    assert cw.link_sub_issue(REF, CHILD, client=client, dry_run=True) == {
        "sub_issue_id": 123
    }
    assert client.calls == [("GET", REF.path, None)] * 2 + [("GET", CHILD.path, None)]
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
    fields: dict[str, Json] = {"FIELD": {"text": evidence}}
    with pytest.raises(cw.Refused, match=reason):
        create_demo(project="PROJECT", fields=fields, client=client)
    assert client.calls == []
    with pytest.raises(cw.Refused, match=reason):
        cw.add_to_project(REF, "PROJECT", fields, client=client)
    assert client.calls == []
    assert not (tmp_path / "audit.jsonl").exists()


def test_create_issue_accepts_tbhbdev_repo() -> None:
    repo = "tbhb-dev/tbhbdev"
    client = RecordingClient(
        issues={f"/repos/{repo}": {"full_name": repo, "visibility": "public"}}
    )
    result = cw.create_issue(repo, "Title", "Body", issue_type="Chore", client=client)
    assert result == cw.IssueRef("tbhb-dev", "tbhbdev", 7)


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
        ("GET", REF.path, None),
        ("GET", CHILD.path, None),
        ("POST", f"{REF.path}/sub_issues", {"sub_issue_id": 123}),
    ]
    assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    (entry,) = audit(tmp_path)
    got = (entry["verb"], entry["scan"], entry["caller"])
    assert got == ("link_sub_issue", "not-needed", "tbhbdev")


def test_link_sub_issue_reuses_same_repo_visibility(tmp_path: Path) -> None:
    child = cw.IssueRef("example", "demo", 9)
    client = RecordingClient(issues={child.path: {"type": {"name": "Epic"}}})
    assert ir.link_sub_issue(REF, child, client=client, dry_run=True) == {
        "sub_issue_id": 123
    }
    assert client.calls == [("GET", REF.path, None), ("GET", child.path, None)]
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
    parent: Json, child: Json, reason: str, dry_run: bool, tmp_path: Path
) -> None:
    client = RecordingClient(issues={REF.path: parent, CHILD.path: child})
    with pytest.raises(cw.Refused) as exc:
        ir.link_sub_issue(REF, CHILD, client=client, dry_run=dry_run)
    assert str(exc.value) == (
        f"Cannot link example/other#9 under example/demo#7: {reason}"
    )
    assert client.calls == [("GET", REF.path, None), ("GET", CHILD.path, None)]
    assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    assert not (tmp_path / "audit.jsonl").exists()


def test_update_comment(scans: list[tuple[str, str]], tmp_path: Path) -> None:
    client = RecordingClient(visibility="public")
    assert cw.update_comment(REF, 555, "Ok", client=client, caller="check") is None
    assert scans == [("Ok", "issue comment")]
    assert audit(tmp_path)[0]["verb"] == "update_comment"
    with pytest.raises(cw.Refused, match="rule test-rule"):
        cw.update_comment(REF, 555, "refuse", client=client)
    with cw.issue_journal.IssueJournal(root=tmp_path / "journal").request("edit-1"):
        cw.update_comment(REF, 555, "Again", client=client, caller="check")
        cw.update_comment(REF, 555, "Again", client=client, caller="check")
    assert client.calls[0][:2] == ("PATCH", "/repos/example/demo/issues/comments/555")
    assert [c[2] for c in client.calls] == [{"body": "Ok"}, {"body": "Again"}]


def test_vale_error_refuses_each_issue_writer_before_any_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def errors(_text: str) -> list[tuple[int, str]]:
        return [(2, "project.Rule")]

    monkeypatch.setattr(issue_client, "vale_errors", errors)
    api = RecordingClient()
    writes = (
        lambda: cw.create_issue(
            "example/demo", "T", "Bad", issue_type="Task", client=api
        ),
        lambda: cw.create_issue(
            "example/demo", "T", "Bad", issue_type="Task", client=api, dry_run=True
        ),
        lambda: cw.add_comment(REF, "Bad", client=api),
        lambda: cw.add_comment(REF, "Bad", client=api, dry_run=True),
        lambda: cw.update_comment(REF, 5, "Bad", client=api),
    )
    for write in writes:
        with pytest.raises(cw.Refused, match=r"\nline 2: vale project\.Rule"):
            write()
    assert api.calls == []


PLAN = cw.IssueRef("example", "demo", 1)


@dataclass
class PlanProject:
    """Issues by path, the plan's member order and every mutating call."""

    order: list[int] = field(default_factory=list)
    parents: dict[int, bool] = field(default_factory=dict)
    writes: list[tuple[str, str]] = field(default_factory=list)
    reads: int = 0
    racing: bool = False

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        number, _, tail = path.partition("/issues/")[2].partition("/")
        tail = tail.partition("?")[0]
        if method != "GET":
            self.writes.append((method, tail))
            return self._write(tail, cast("Json", payload))
        if tail == "sub_issues":
            self.reads += 1
            if self.racing and self.reads == 1:
                self.order.append(7)
            return cast("Json", cast("object", [{"id": 100 + n} for n in self.order]))
        parent = {"parent_issue_url": "x"} if self.parents.get(int(number)) else {}
        return {"id": 100 + int(number), **({"type": {"name": "Plan"}} | parent)}

    def _write(self, tail: str, payload: Json) -> Json:
        member = cast("int", payload["sub_issue_id"]) - 100
        if tail == "sub_issues":
            self.order.append(member)
        elif tail == "sub_issue":
            self.order.remove(member)
        else:
            self.order.remove(member)
            key = "before_id" if "before_id" in payload else "after_id"
            anchor = self.order.index(cast("int", payload[key]) - 100)
            self.order.insert(anchor + (key == "after_id"), member)
        return {}


def plan_write(
    project: PlanProject, op: str, number: int, rank: int | None = None, guard: str = ""
) -> Json:
    change = pm.PlanChange(
        op, cw.IssueRef("example", "demo", number), rank, guard or None
    )
    return pm.write_members(PLAN, change, client=cast("issue_client.Client", project))


def test_plan_members_append_reorder_and_drop_read_the_order_back() -> None:
    project = PlanProject(order=[2, 3])
    assert plan_write(project, "append", 4)["members"] == [102, 103, 104]
    assert project.writes == [("POST", "sub_issues")]
    inserted = plan_write(project, "append", 5, 1)
    assert project.order == [5, 2, 3, 4]
    plan_write(project, "reorder", 4, 2, guard=cast("str", inserted["revision"]))
    assert project.order == [5, 4, 2, 3]
    dropped = plan_write(project, "drop", 2)
    assert dropped["revision"] == pm.revision([105, 104, 103])


@pytest.mark.parametrize(
    ("op", "number", "rank", "message"),
    [
        ("append", 2, None, "already a member"),
        ("append", 3, 4, "rank 4 is outside 1..3"),
        ("append", 1, None, "its own member"),
        ("append", 8, None, "already has a parent"),
        ("reorder", 2, None, "needs a rank"),
        ("drop", 5, None, "is not a member"),
    ],
)
def test_plan_members_refuses_bad_changes_without_writing(
    op: str, number: int, rank: int | None, message: str
) -> None:
    project = PlanProject(order=[2, 6], parents={8: True})
    with pytest.raises(cw.Refused, match=message):
        plan_write(project, op, number, rank)
    with pytest.raises(cw.Refused, match="stale membership"):
        plan_write(project, "drop", 2, guard="000000000000")
    assert project.writes == []


def test_plan_members_read_back_that_misses_the_change_fails() -> None:
    project = PlanProject(order=[2, 3])
    rest = project.rest
    project.rest = lambda m, p, d=None: rest(m, p, d) if m == "GET" else {}  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="does not show the drop"):
        plan_write(project, "drop", 2)


def test_plan_members_ranked_append_places_after_a_concurrent_addition() -> None:
    project = PlanProject(order=[2, 3], racing=True)
    result = plan_write(project, "append", 4, 3)
    assert project.order == [2, 3, 4, 7]
    assert result["members"] == [102, 103, 104, 107]


def test_plan_members_dry_run_names_the_steps_and_the_order_read() -> None:
    project = PlanProject(order=[2, 3])
    guard = pm.revision([102, 103])
    change = pm.PlanChange("append", cw.IssueRef("example", "demo", 4), 1, guard)
    result = pm.write_members(
        PLAN, change, client=cast("issue_client.Client", project), dry_run=True
    )
    assert result["steps"] == ["resolve_member", "link_sub_issue", "reorder_sub_issue"]
    assert result["revision"] == guard
    assert project.writes == []


def test_plan_members_rejected_link_releases_the_reservation(tmp_path: Path) -> None:
    project = PlanProject(order=[2])
    rest = project.rest

    def reject(method: str, path: str, payload: Json | None = None) -> Json:
        if method == "POST":
            raise subprocess.CalledProcessError(
                1, "gh", stderr="gh: Unprocessable Entity (HTTP 422)"
            )
        return rest(method, path, payload)

    project.rest = reject  # type: ignore[method-assign]
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    with (
        journal.request("r1", release_rejected=True),
        pytest.raises(subprocess.CalledProcessError),
    ):
        plan_write(project, "append", 4)
    assert journal.receipt("r1") is None


def test_plan_members_crashed_write_resumes_at_its_first_unfinished_step(
    tmp_path: Path,
) -> None:
    project = PlanProject(order=[2, 3])
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def crash(receipt: object, step: str, *args: object, **kw: object) -> object:
        updated = advance(receipt, step, *args, **kw)  # type: ignore[arg-type]
        if step == "link_sub_issue":
            message = "crashed after recording the link"
            raise RuntimeError(message)
        return updated

    journal.advance = crash  # type: ignore[method-assign]
    with journal.request("r1"), pytest.raises(RuntimeError, match="crashed"):
        plan_write(project, "append", 4, 1)
    assert project.order == [2, 3, 4]

    with cw.issue_journal.IssueJournal(root=journal.root).request("r1"):
        done = plan_write(project, "append", 4, 1)
    assert done["members"] == [104, 102, 103]
    assert [w for w in project.writes if w[1] == "sub_issues"] == [
        ("POST", "sub_issues")
    ]
