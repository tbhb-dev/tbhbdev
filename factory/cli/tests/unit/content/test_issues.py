import json
import subprocess
from dataclasses import dataclass, field
from typing import Protocol, cast
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest

from tbhbdev.content import issues as cw
from tbhbdev.content import org_fields as of
from tbhbdev.content_model import Refused
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request.close import main as close_main

type Call = tuple[str, str, cw.Json | None]
REF = cw.IssueRef("example", "demo", 7)
CHILD = cw.IssueRef("example", "other", 9)
VISIBILITIES: list[str] = []
ITEM: cw.Json = {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}}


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
            return {
                "data": {
                    "node": {"id": variables["project"], "public": self.project_public}
                }
            }
        self.calls.append(("graphql", query, variables))
        return ITEM


@pytest.fixture(autouse=True)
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


def test_project(tmp_path: Path) -> None:
    client = RecordingClient()
    cw.create_issue(
        "example/demo",
        "Title",
        "Body",
        issue_type="Task",
        project="PROJECT",
        fields={"FIELD": {"singleSelectOptionId": "OPTION"}},
        client=client,
    )
    assert client.calls[1:] == [
        ("GET", REF.path, None),
        ("graphql", cw.ADD_ITEM, {"project": "PROJECT", "content": "ISSUE"}),
        (
            "graphql",
            cw.SET_FIELD,
            {
                "project": "PROJECT",
                "item": "ITEM",
                "field": "FIELD",
                "value": {"singleSelectOptionId": "OPTION"},
            },
        ),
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


@pytest.mark.parametrize(
    ("reason", "wire"),
    [
        ("completed", "completed"),
        ("not-planned", "not_planned"),
        ("duplicate", "duplicate"),
    ],
)
@pytest.mark.parametrize("comment", [None, "Done\n"])
def test_close_issue(
    reason: str, wire: str, comment: str | None, tmp_path: Path
) -> None:
    box = "x" if reason == "completed" else " "
    client = RecordingClient(body=f"## Acceptance criteria\n- [{box}] Show preview")
    cw.close_issue(REF, reason, comment=comment, client=client)
    expected: list[Call] = [("GET", REF.path, None)] if reason == "completed" else []
    if comment is not None:
        expected.append(("POST", f"{REF.path}/comments", {"body": comment}))
    assert client.calls == [
        *expected,
        ("PATCH", REF.path, {"state": "closed", "state_reason": wire}),
    ]
    assert audit(tmp_path)[-1]["verb"] == "close_issue"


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


@pytest.mark.parametrize(
    "case",
    [
        ("public", "private", "Initiative", "Epic"),
        ("private", "private", "Epic", "Feature"),
        ("private", "public", "Feature", "Task"),
        ("private", "public", "Feature", "Defect"),
        ("private", "public", "Feature", "Chore"),
        ("private", "public", "Feature", "Spike"),
        ("private", "public", "Feature", "Research"),
    ],
)
def test_link_sub_issue(
    case: tuple[str, str, str, str],
    tmp_path: Path,
    scans: list[tuple[str, str]],
) -> None:
    parent_vis, child_vis, parent_type, child_type = case
    client = RecordingClient(
        visibility=parent_vis,
        full_name="example/demo",
        other_visibility=child_vis,
        issues={
            REF.path: {"id": 456, "type": {"name": parent_type}},
            CHILD.path: {"type": {"name": child_type}},
        },
    )
    assert cw.link_sub_issue(REF, CHILD, client=client) is None
    assert client.calls == [
        ("GET", CHILD.path, None),
        ("GET", REF.path, None),
        ("POST", f"{REF.path}/sub_issues", {"sub_issue_id": 123}),
    ]
    assert client.reads == ["/repos/example/demo", "/repos/example/other"]
    (entry,) = audit(tmp_path)
    assert (entry["verb"], entry["scan"]) == ("link_sub_issue", "not-needed")
    assert entry["caller"] == "tbhbdev"
    assert scans == []


def test_link_sub_issue_reuses_same_repo_visibility(tmp_path: Path) -> None:
    child = cw.IssueRef("example", "demo", 9)
    client = RecordingClient(
        full_name="example/demo", issues={child.path: {"type": {"name": "Epic"}}}
    )
    assert cw.link_sub_issue(REF, child, client=client, dry_run=True) == {
        "sub_issue_id": 123
    }
    assert client.calls == [("GET", child.path, None), ("GET", REF.path, None)]
    assert client.reads == ["/repos/example/demo"]
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    ("parent", "child", "reason"),
    [
        (
            {"type": {"name": "Feature"}},
            {"type": {"name": child_type}},
            f"a private parent cannot have a public {child_type} child",
        )
        for child_type in ("Initiative", "Epic", "Feature")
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
        (
            parent,
            {"type": {"name": "Task"}},
            "only a private Feature can have a public leaf child",
        )
        for parent in (
            {"type": {"name": "Epic"}},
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
    client = RecordingClient(
        full_name="example/demo", issues={REF.path: parent, CHILD.path: child}
    )
    with pytest.raises(cw.Refused) as exc:
        cw.link_sub_issue(REF, CHILD, client=client, dry_run=dry_run)
    assert str(exc.value) == (
        f"Cannot link example/other#9 under example/demo#7: {reason}"
    )
    assert client.calls == [("GET", CHILD.path, None), ("GET", REF.path, None)]
    assert client.reads == ["/repos/example/demo", "/repos/example/other"]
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
            "DELETE",
            "/sub_issue",
            "sub_issue_id",
            True,
        ),
        (
            cw.link_dependency,
            "link_dependency",
            "POST",
            "/dependencies/blocked_by",
            "issue_id",
            True,
        ),
        (
            cw.unlink_dependency,
            "unlink_dependency",
            "DELETE",
            "/dependencies/blocked_by/123",
            "issue_id",
            False,
        ),
    ],
)
def test_relationship_write(
    case: tuple[RelationshipWrite, str, str, str, str, bool],
    tmp_path: Path,
) -> None:
    write, verb, method, suffix, id_field, has_body = case
    client = RecordingClient()
    other = cw.IssueRef("example", "other", 9)
    payload: cw.Json = {id_field: 123}
    assert write(REF, other, client=client, caller="import", dry_run=True) == payload
    assert client.calls == [("GET", other.path, None)]
    assert not (tmp_path / "audit.jsonl").exists()

    assert write(REF, other, client=client) is None
    assert client.calls[1:] == [
        ("GET", other.path, None),
        (method, f"{REF.path}{suffix}", payload if has_body else None),
    ]
    (entry,) = audit(tmp_path)
    assert (entry["verb"], entry["caller"], entry["scan"]) == (
        verb,
        "tbhbdev",
        "not-needed",
    )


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


def test_default_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[list[str], cw.Json | None]] = []

    def run(
        argv: list[str],
        *,
        input: str,  # noqa: A002 -- subprocess keyword.
        capture_output: bool,
        text: bool,
        check: bool,
    ) -> subprocess.CompletedProcess[str]:
        assert (capture_output, text, check) == (True, True, True)
        payload = json.loads(input)
        calls.append((argv, payload))
        result = (
            ITEM
            if argv[4] == "graphql"
            else {"number": 7, "id": 123, "node_id": "ISSUE"}
        )
        if argv[4] == "/repos/example/demo":
            result = {"full_name": "example/demo", "visibility": "public"}
        return subprocess.CompletedProcess(argv, 0, json.dumps(result))

    monkeypatch.setattr(cw.subprocess, "run", run)
    cw.create_issue("example/demo", "Title", "Body", issue_type="Task")
    cw.add_comment(REF, "Comment")
    cw.close_issue(REF, "completed")
    cw.link_sub_issue(REF, REF)
    cw.add_to_project(REF, "PROJECT")
    assert calls[0] == (["gh", "api", "--method", "GET", "/repos/example/demo"], None)
    assert calls[1] == (
        ["gh", "api", "--method", "POST", "/repos/example/demo/issues", "--input", "-"],
        {"title": "Title", "body": "Body", "type": "Task", "labels": []},
    )
    assert (["gh", "api", "--method", "GET", REF.path], None) in calls
    assert calls[-1][1] == {
        "query": cw.ADD_ITEM,
        "variables": {"project": "PROJECT", "content": "ISSUE"},
    }
    monkeypatch.delenv("TBHBDEV_AUDIT_LOG")
    monkeypatch.setenv("HOME", str(tmp_path))
    cw.add_comment(REF, "Default audit")
    assert (tmp_path / ".local/state/tbhb/content-audit.jsonl").is_file()


def test_failed_writes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def failed(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(1, "gh")

    monkeypatch.setattr(cw.subprocess, "run", failed)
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

    monkeypatch.setattr(cw.subprocess, "run", graph_error)
    with pytest.raises(RuntimeError, match="GitHub GraphQL write failed"):
        cw.add_to_project(REF, "PROJECT")
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("caller", ["tbhbdev", "pm"])
def test_audit_caller(caller: str, tmp_path: Path) -> None:
    client = RecordingClient()
    cw.create_issue(
        "example/demo",
        "Title",
        "Body",
        issue_type="Task",
        project="PROJECT",
        fields={"FIELD": {"text": "value"}},
        client=client,
        caller=caller,
    )
    cw.add_comment(REF, "Comment", client=client, caller=caller)
    cw.close_issue(REF, "completed", comment="Done", client=client, caller=caller)
    cw.link_sub_issue(REF, REF, client=client, caller=caller)
    assert len(audit(tmp_path)) == 7
    assert {entry["caller"] for entry in audit(tmp_path)} == {caller}


@pytest.mark.parametrize("comment", [None, "Done"])
def test_dry_run_text(comment: str | None, tmp_path: Path) -> None:
    client = RecordingClient()
    assert cw.create_issue(
        "example/demo",
        "Title",
        "Body",
        issue_type="Task",
        client=client,
        dry_run=True,
    ) == {"title": "Title", "body": "Body", "type": "Task", "labels": []}
    assert cw.add_comment(REF, "Comment", client=client, dry_run=True) == {
        "body": "Comment"
    }
    payload: cw.Json = {"state": "closed", "state_reason": "completed"}
    expected = {"comment": {"body": comment}, "issue": payload} if comment else payload
    assert (
        cw.close_issue(
            REF,
            "completed",
            comment=comment,
            client=client,
            dry_run=True,
        )
        == expected
    )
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
    assert (
        cw.add_to_project(REF, "PROJECT", fields, client=client, dry_run=True)
        == project
    )
    created = cw.create_issue(
        "example/demo",
        "Title",
        "Body",
        issue_type="Task",
        project="PROJECT",
        fields=fields,
        client=client,
        dry_run=True,
    )
    project["add_item"] = {
        "query": cw.ADD_ITEM,
        "variables": {
            "project": "PROJECT",
            "content": "<created-issue-node-id>",
        },
    }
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
        with pytest.raises(cw.Refused, match="visibility"):
            cw.create_issue(
                "example/demo", "Title", "Body", issue_type="Task", client=client
            )
        with pytest.raises(cw.Refused, match="visibility"):
            cw.add_comment(REF, "Comment", client=client)
        assert client.calls == []
        assert VISIBILITIES == []
    else:
        cw.create_issue(
            "example/demo", "Title", "Body", issue_type="Task", client=client
        )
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
        cw.create_issue(
            "example/demo",
            "Title",
            "Body",
            issue_type="Task",
            project="PROJECT",
            fields=fields,
            client=client,
        )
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


ORG_FIELDS: list[cw.Json] = [
    {
        "id": "F_PRIORITY",
        "name": "Priority",
        "dataType": "SINGLE_SELECT",
        "audience": "ORGANIZATION",
        "options": [{"id": "O_HIGH", "name": "High"}, {"id": "O_LOW", "name": "Low"}],
    },
    {
        "id": "F_READY",
        "name": "Readiness",
        "dataType": "TEXT",
        "audience": "PUBLIC",
        "options": [],
    },
    {
        "id": "F_ID",
        "name": "ID",
        "dataType": "NUMBER",
        "audience": "ORGANIZATION",
        "options": [],
    },
]
WORK_TYPE: cw.Json = {
    "id": "F_WORK",
    "name": "Work type",
    "dataType": "SINGLE_SELECT",
    "audience": "ORGANIZATION",
    "options": [{"id": "O_BUILD", "name": "Build"}],
}


@dataclass
class OrgClient:
    """An issue with stored field values; `hidden` names are unreadable here."""

    values: dict[str, object] = field(
        default_factory=lambda: {"Priority": "Low", "Readiness": "Ready", "ID": 12}
    )
    declared: list[cw.Json] = field(default_factory=lambda: list(ORG_FIELDS))
    hidden: frozenset[str] = frozenset()
    issue_type: str = "Task"
    mutations: list[cw.Json] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: cw.Json | None = None) -> cw.Json:
        assert payload is None
        if path == "/repos/example/demo":
            return {"visibility": "private", "full_name": "example/demo"}
        assert (method, path) == ("GET", "/repos/example/demo/issues/7")
        return {"node_id": "ISSUE", "type": {"name": self.issue_type}}

    def graphql(self, query: str, variables: cw.Json) -> cw.Json:
        if query == of.ORG_FIELDS:
            return {"data": {"organization": {"issueFields": {"nodes": self.declared}}}}
        if query == of.ISSUE_FIELD_VALUES:
            nodes = [
                {
                    "field": {"id": item["id"], "name": item["name"]},
                    "viewerCanRead": item["name"] not in self.hidden,
                    "value": self.values.get(str(item["name"])),
                }
                for item in self.declared
            ]
            return {
                "data": {
                    "repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}
                }
            }
        assert query == of.SET_ORG_FIELDS
        self.mutations.append(variables)
        return {"data": {}}


def test_org_fields_read_tells_no_access_from_empty() -> None:
    reader = OrgClient(values={"Priority": "High", "ID": 12}, hidden=frozenset({"ID"}))
    assert of.read_org_fields(REF, client=reader) == {
        "Priority": of.OrgFieldValue("High"),
        "Readiness": of.OrgFieldValue(None),
        "ID": of.OrgFieldValue(None, readable=False),
    }


def test_two_readers_and_the_partial_update() -> None:
    owner = OrgClient()
    guest = OrgClient(hidden=frozenset({"Readiness", "ID"}))
    assert of.read_org_fields(REF, client=owner)["ID"] == of.OrgFieldValue(12)
    assert of.read_org_fields(REF, client=guest)["ID"].readable is False
    of.set_org_fields(REF, {"Priority": "High"}, client=guest)
    assert guest.mutations == [
        {
            "issue": "ISSUE",
            "fields": [{"fieldId": "F_PRIORITY", "singleSelectOptionId": "O_HIGH"}],
        }
    ]


def test_edit_changes_only_the_selected_field() -> None:
    client = OrgClient()
    before = of.read_org_fields(REF, client=client)
    of.set_org_fields(REF, {"Priority": "High"}, client=client)
    (request,) = client.mutations
    sent = cast("list[cw.Json]", request["fields"])
    assert [item["fieldId"] for item in sent] == ["F_PRIORITY"]
    client.values["Priority"] = "High"
    after = of.read_org_fields(REF, client=client)
    assert {k: v for k, v in after.items() if k != "Priority"} == {
        k: v for k, v in before.items() if k != "Priority"
    }
    assert after["Priority"] == of.OrgFieldValue("High")


def test_value_kinds() -> None:
    client = OrgClient()
    of.set_org_fields(REF, {"Readiness": "Ready", "ID": 13}, client=client)
    assert client.mutations[0]["fields"] == [
        {"fieldId": "F_READY", "textValue": "Ready"},
        {"fieldId": "F_ID", "numberValue": 13},
    ]


def test_create_supplies_each_declared_field() -> None:
    client = OrgClient()
    with pytest.raises(Refused, match=r"missing.*ID.*Readiness"):
        of.set_org_fields(REF, {"Priority": "Low"}, create=True, client=client)
    full: dict[str, str | float] = {"Priority": "Low", "Readiness": "Ready", "ID": 1}
    of.set_org_fields(REF, full, create=True, client=client)
    assert len(client.mutations) == 1


def test_incident_has_no_work_type() -> None:
    client = OrgClient(declared=[*ORG_FIELDS, WORK_TYPE], issue_type="Incident")
    full: dict[str, str | float] = {"Priority": "Low", "Readiness": "Ready", "ID": 1}
    of.set_org_fields(REF, full, create=True, client=client)
    with pytest.raises(Refused, match="Incident"):
        of.set_org_fields(REF, {"Work type": "Build"}, client=client)
    task = OrgClient(declared=[*ORG_FIELDS, WORK_TYPE])
    with pytest.raises(Refused, match=r"missing.*Work type"):
        of.set_org_fields(REF, full, create=True, client=task)


@pytest.mark.parametrize(
    "values",
    [{"Nope": "x"}, {"Priority": "Urgent"}],
)
def test_unknown_field_or_option_is_refused(values: dict[str, str]) -> None:
    client = OrgClient()
    with pytest.raises(Refused):
        of.set_org_fields(REF, values, client=client)
    assert client.mutations == []


def test_preview_lists_ids_and_audience_without_mutation() -> None:
    client = OrgClient()
    preview = of.preview_org_fields(REF, {"Priority": "High", "ID": 3}, client=client)
    assert preview == {
        "query": of.SET_ORG_FIELDS,
        "fields": [
            {
                "field": "Priority",
                "field_id": "F_PRIORITY",
                "option_id": "O_HIGH",
                "audience": "ORGANIZATION",
            },
            {
                "field": "ID",
                "field_id": "F_ID",
                "option_id": None,
                "audience": "ORGANIZATION",
            },
        ],
    }
    assert client.mutations == []


def test_org_field_write_is_audited_and_scanned(
    scans: list[tuple[str, str]], tmp_path: Path
) -> None:
    of.set_org_fields(REF, {"Readiness": "Ready"}, client=OrgClient(), caller="t")
    assert scans == [("Ready", "issue field")]
    assert [e["verb"] for e in audit(tmp_path)] == ["set_org_fields"]
