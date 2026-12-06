import json
import subprocess
from dataclasses import dataclass, field
from functools import partial
from typing import Protocol
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest

from tbhbdev import secrets, userconfig
from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.agent import model as agent_model
from tbhbdev.agent.decisions import config as agent_config
from tbhbdev.content import issues as cw
from tbhbdev.gh_app import api as gh_app_api
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request.close import main as close_main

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
    [("comment", 1), ("close", 1), ("project", 1), ("project", 2)],
)
def test_journal_retries_only_pending_writes(
    kind: str,
    interrupt_after: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write = JOURNALED_WRITES[kind]
    baseline, client = RecordingClient(), RecordingClient()
    write(baseline, "Done")
    journal = cw.issue_journal.IssueJournal(root=tmp_path / "journal")
    advance = journal.advance

    def interrupt(
        receipt: cw.issue_journal.IssueReceipt,
        step: str,
        issue_id: str,
        *,
        data: dict[str, str] | None = None,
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
    journal = cw.issue_journal.IssueJournal(root=journal.root)
    with journal.request("original", expected_revision=0):
        write(client, "Done")
    assert client.calls == baseline.calls
    receipt = journal.receipt("original")
    assert receipt is not None
    assert (receipt.status, receipt.revisions["current"]) == ("completed", 1)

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


@pytest.mark.parametrize(
    "case",
    [
        ("public", "private", "Initiative", "Epic"),
        ("private", "private", "Epic", "Feature"),
        ("private", "private", "Epic", "Research"),
        ("private", "public", "Feature", "Task"),
        ("private", "public", "Feature", "Defect"),
        ("private", "public", "Feature", "Chore"),
        ("private", "public", "Feature", "Spike"),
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
            "Research can only have an Epic parent"
            if child_type == "Research"
            else f"a private parent cannot have a public {child_type} child",
        )
        for child_type in ("Initiative", "Epic", "Feature", "Research")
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
    client = RecordingClient(issues={REF.path: parent, CHILD.path: child})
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


def _agent_table(**account_extra: object) -> dict[str, object]:
    account: dict[str, object] = {
        "signing": "example-vault/example-sign/key",
        **account_extra,
    }
    return {
        "launch_wait_seconds": 5,
        "agy_timeout": "5m",
        "kill_grace_seconds": 5,
        "sockets_dir": "/run/example/sockets",
        "sandbox": {
            "audit_dir": "/run/example/audit",
            "path": {"linux": ["/usr/bin"], "macos": ["/usr/bin"]},
        },
        "credentials": {"agent": account},
        "claude": {
            "default_profile": "default",
            "profiles": {"default": {"token": "v/i/f"}},
        },
        "host": [
            {
                "name": "box",
                "os": "linux",
                "shell": "bash",
                "account": "agent",
                "accounts": ["agent"],
            }
        ],
    }


def _issues_settings(
    *,
    client_id: str | None = "example-vault/issues-app/client_id",
    pem: str | None = "example-vault/issues-app/private_key",
) -> agent_model.Settings:
    return agent_model.Settings(
        launch_wait_seconds=5,
        agy_timeout_seconds=300,
        kill_grace_seconds=5,
        max_run_minutes=None,
        sockets_dir="/run/example/sockets",
        sandbox=agent_model.Sandbox(
            audit_dir="/run/example/audit",
            path=agent_model.SandboxPath(linux=("/usr/bin",), macos=("/usr/bin",)),
        ),
        codex=agent_model.Codex(agent_model.WebSearch.LIVE, agent_model.WebSearch.LIVE),
        credentials=(
            agent_model.Credentials(
                account="agent",
                gh=None,
                docker=None,
                reviews_app_client_id=None,
                reviews_app_pem=None,
                signing="example-vault/example-sign/key",
                issues_app_client_id=client_id,
                issues_app_pem=pem,
            ),
        ),
        claude=agent_model.Claude(
            default_profile="default",
            profiles=(agent_model.ClaudeProfile(name="default", token="v/i/f"),),  # noqa: S106
        ),
        hosts=(
            agent_model.Host(  # noqa: S604
                name="box",
                os=agent_model.Os.LINUX,
                shell="bash",
                account="agent",
                accounts=("agent",),
            ),
        ),
    )


def test_issues_app_config_validation() -> None:
    parsed = agent_config.parse(
        _agent_table(
            issues_app_client_id="example-vault/issues-app/client_id",
            issues_app_pem="example-vault/issues-app/private_key",
        )
    ).credentials[0]
    assert parsed.issues_app_client_id == "example-vault/issues-app/client_id"
    assert parsed.issues_app_pem == "example-vault/issues-app/private_key"

    without_app = agent_config.parse(_agent_table()).credentials[0]
    assert without_app.issues_app_client_id is None
    assert without_app.issues_app_pem is None

    with pytest.raises(agent_model.Invalid, match="issues_app_pem is required"):
        agent_config.parse(
            _agent_table(issues_app_client_id="example-vault/issues-app/client_id")
        )
    with pytest.raises(agent_model.Invalid, match="issues_app_client_id is required"):
        agent_config.parse(
            _agent_table(issues_app_pem="example-vault/issues-app/private_key")
        )


def test_issues_token_requests_repo_and_permissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    creds = _issues_settings().credentials[0]
    mint_calls: list[tuple[str, dict[str, str]]] = []
    values = {
        "example-vault/issues-app/client_id": "issues-client-1",
        "example-vault/issues-app/private_key": "issues-pem-1",
    }
    monkeypatch.setattr(secrets, "read", values.__getitem__)

    def fake_mint(
        _env: object,
        *,
        app_id: str,
        pem: str,
        repository: str,
        permissions: dict[str, str],
    ) -> gh_app_api.Minted:
        assert (app_id, pem) == ("issues-client-1", "issues-pem-1")
        mint_calls.append((repository, permissions))
        return gh_app_api.Minted(token="app-tok", expires_at=3600)  # noqa: S106

    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    assert agent_credentials.issues_token(creds, "example/demo") == "app-tok"
    assert (
        agent_credentials.issues_token(creds, "example/demo", projects=True)
        == "app-tok"
    )
    assert mint_calls == [
        ("example/demo", {"issues": "write"}),
        ("example/demo", {"issues": "write", "organization_projects": "write"}),
    ]

    missing = _issues_settings(client_id=None, pem=None).credentials[0]
    with pytest.raises(agent_model.Invalid, match="issues App credentials"):
        agent_credentials.issues_token(missing, "example/demo")


def test_default_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[list[str], cw.Json | None, dict[str, str] | None]] = []
    token_requests: list[tuple[str, bool]] = []
    app_cred = "example-issues-app"
    project_cred = "example-issues-project"
    monkeypatch.setenv("GH_TOKEN", "caller-login")
    monkeypatch.setenv("GITHUB_TOKEN", "caller-env")
    monkeypatch.setattr(cw.agent_settings, "load", _issues_settings)

    def fake_issues_token(
        _creds: agent_model.Credentials, repository: str, *, projects: bool = False
    ) -> str:
        token_requests.append((repository, projects))
        return project_cred if projects else app_cred

    monkeypatch.setattr(cw.agent_credentials, "issues_token", fake_issues_token)

    def run(
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        assert (kwargs["capture_output"], kwargs["text"], kwargs["check"]) == (
            True,
            True,
            True,
        )
        raw_input = kwargs["input"]
        assert isinstance(raw_input, str)
        payload = json.loads(raw_input)
        calls.append((argv, payload, env))
        result = (
            ITEM
            if argv[4] == "graphql"
            else {"number": 7, "id": 123, "node_id": "ISSUE"}
        )
        if argv[4] == "/repos/example/demo":
            result = {"full_name": "example/demo", "visibility": "public"}
        return subprocess.CompletedProcess(argv, 0, json.dumps(result))

    monkeypatch.setattr(cw.subprocess, "run", run)
    create_demo()
    cw.add_comment(REF, "Comment")
    cw.close_issue(REF, "completed")
    cw.link_sub_issue(REF, REF)
    cw.add_to_project(REF, "PROJECT")
    assert calls[0][:2] == (
        ["gh", "api", "--method", "GET", "/repos/example/demo"],
        None,
    )
    assert calls[0][2] is None
    assert calls[1][:2] == (
        ["gh", "api", "--method", "POST", "/repos/example/demo/issues", "--input", "-"],
        {"title": "Title", "body": "Body", "type": "Task", "labels": []},
    )
    assert calls[1][2] is not None
    assert calls[1][2]["GH_TOKEN"] == app_cred
    assert "GITHUB_TOKEN" not in calls[1][2]
    assert (["gh", "api", "--method", "GET", REF.path], None, None) in calls
    assert calls[-1][1] == {
        "query": cw.ADD_ITEM,
        "variables": {"project": "PROJECT", "content": "ISSUE"},
    }
    assert calls[-1][2] is not None
    assert calls[-1][2]["GH_TOKEN"] == project_cred
    assert token_requests == [
        ("example/demo", False),
        ("example/demo", False),
        ("example/demo", False),
        ("example/demo", False),
        ("example/demo", True),
    ]
    monkeypatch.delenv("TBHBDEV_AUDIT_LOG")
    monkeypatch.setenv("HOME", str(tmp_path))
    cw.add_comment(REF, "Default audit")
    assert (tmp_path / ".local/state/tbhb/content-audit.jsonl").is_file()


def test_writes_fail_without_issues_app_and_reads_still_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        if argv[4] == "/repos/example/demo":
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"full_name": "example/demo", "visibility": "public"}),
            )
        if argv[4] == "graphql":
            return subprocess.CompletedProcess(
                argv, 0, json.dumps({"data": {"node": {"id": "P", "public": True}}})
            )
        return subprocess.CompletedProcess(
            argv,
            0,
            json.dumps({"number": 7, "id": 123, "node_id": "ISSUE", "body": ""}),
        )

    monkeypatch.setattr(cw.subprocess, "run", run)
    monkeypatch.setattr(
        cw.agent_settings,
        "load",
        lambda: _issues_settings(client_id=None, pem=None),
    )

    # Reads and dry runs work without the issues app configured.
    assert (
        cw.GhClient().rest("GET", "/repos/example/demo")["full_name"] == "example/demo"
    )
    assert create_demo(dry_run=True) == {
        "title": "Title",
        "body": "Body",
        "type": "Task",
        "labels": [],
    }

    # Writes refuse with no login fallback.
    calls.clear()
    with pytest.raises(cw.Refused, match="issues App credentials"):
        create_demo()
    assert calls == [["gh", "api", "--method", "GET", "/repos/example/demo"]]

    monkeypatch.setattr(
        cw.agent_settings,
        "load",
        lambda: (_ for _ in ()).throw(userconfig.ConfigError("no config")),
    )
    with pytest.raises(cw.Refused, match="no config"):
        cw.add_comment(REF, "Comment")
    assert not (tmp_path / "audit.jsonl").exists()


def test_failed_writes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fake_token(*_args: object, **_kwargs: object) -> str:
        return "app-token"

    monkeypatch.setattr(cw.agent_settings, "load", _issues_settings)
    monkeypatch.setattr(cw.agent_credentials, "issues_token", fake_token)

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
