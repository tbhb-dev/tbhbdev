import copy
import json
import subprocess
import uuid
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock
lazy from collections.abc import Callable, Mapping
lazy from pathlib import Path

import pytest

from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.content import issue_client, issue_journal, issue_roll_up, issues
from tbhbdev.content import org_fields as of
from tbhbdev.content.issue_edit import IssueEdit, edit_issue
from tbhbdev.content.issues import TransitionContext
from tbhbdev.content_model import Json, Refused
from tbhbdev.content_vet import Finding

REF = issues.IssueRef("example", "demo", 7)


def field_spec(field_id: str, name: str, kind: str, visibility: str) -> Json:
    return {"id": field_id, "name": name, "dataType": kind, "visibility": visibility}


ORG_FIELDS: list[Json] = [
    {
        **field_spec("F_PRIORITY", "Priority", "SINGLE_SELECT", "RESTRICTED"),
        "options": [{"id": "O_HIGH", "name": "High"}, {"id": "O_LOW", "name": "Low"}],
    },
    field_spec("F_READY", "Readiness", "TEXT", "ALL"),
    field_spec("F_ID", "ID", "NUMBER", "RESTRICTED"),
]
TAGS_FIELD = field_spec("F_TAGS", "Tags", "MULTI_SELECT", "ALL")
WORK_TYPE: Json = {
    **field_spec("F_WORK", "Work type", "SINGLE_SELECT", "RESTRICTED"),
    "options": [{"id": "O_BUILD", "name": "Build"}],
}
COMPLETE_VALUES: dict[str, str | float] = {
    "Priority": "Low",
    "Readiness": "Ready",
    "ID": 1,
}


@pytest.fixture(autouse=True)
def scans(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[tuple[str, str]]:
    seen: list[tuple[str, str]] = []

    def scan(
        text: str, what: str, *, root: Path, gitleaks: str, visibility: str
    ) -> None:
        assert (root, gitleaks) == (tmp_path, "gitleaks")
        assert visibility == "PRIVATE"
        seen.append((text, what))

    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setattr(issues, "root", lambda: tmp_path)

    def find_tool(name: str, **_kwargs: object) -> str:
        return name

    monkeypatch.setattr(issues, "find_tool", find_tool)
    monkeypatch.setattr(issues.secret_scan, "scan", scan)
    return seen


@dataclass
class OrgClient:
    """Serve canned GitHub field data and record mutations."""

    nodes: list[Json] = field(default_factory=list)
    declared: list[Json] = field(default_factory=lambda: list(ORG_FIELDS))
    issue_type: str = "Task"
    mutations: list[Json] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert payload is None
        if path == "/repos/example/demo":
            return {"visibility": "private", "full_name": "example/demo"}
        assert (method, path) == ("GET", "/repos/example/demo/issues/7")
        return {"node_id": "ISSUE", "type": {"name": self.issue_type}}

    def graphql(self, query: str, variables: Json) -> Json:
        if query == of.ORG_FIELDS:
            return {"data": {"organization": {"issueFields": {"nodes": self.declared}}}}
        if query == of.ISSUE_FIELD_VALUES:
            issue = {"issueFieldValues": {"nodes": self.nodes}}
            return {"data": {"repository": {"issue": issue}}}
        assert query == of.SET_ORG_FIELDS
        self.mutations.append(variables)
        return {"data": {}}


def test_org_fields_read_returns_each_value_kind() -> None:
    reader = OrgClient(
        nodes=[
            {"selected": "High", "field": {"name": "Priority"}},
            {"text": "", "field": {"name": "Readiness"}},
            {"number": 12.5, "field": {"name": "ID"}},
            {"date": "2026-01-02", "field": {"name": "Due"}},
            {"multi": "a,b", "field": {"name": "Tags"}},
        ]
    )
    fields = of.read_org_fields(REF, client=reader)
    assert {name: field.value for name, field in fields.items()} == {
        "Priority": "High",
        "Readiness": "",
        "ID": 12.5,
        "Due": "2026-01-02",
        "Tags": "a,b",
    }
    assert all(field.readable for field in fields.values())


def test_org_fields_read_omits_entries_without_value_or_name() -> None:
    reader = OrgClient(
        nodes=[
            {"text": "x"},
            {"text": "y", "field": {}},
            {},
            {"text": None, "field": {"name": "Readiness"}},
            {"text": "", "field": {"name": "Empty"}},
        ]
    )
    assert of.read_org_fields(REF, client=reader) == {"Empty": of.OrgFieldValue("")}


@pytest.mark.parametrize(
    ("vault_status", "status", "readiness", "verification"),
    [
        ("Draft", "Backlog", "Draft", None),
        ("Needs info", "Backlog", "Needs info", None),
        ("Parked", "Backlog", "Parked", None),
        ("Unverified", "Backlog", "Draft", "Unverified"),
        ("Ready", "Todo", "Ready", None),
        ("In progress", "In progress", "Ready", None),
        ("In review", "In review", "Ready", None),
        ("Closed", "Done", None, None),
        ("Superseded", "Not planned", None, None),
        ("Superseded", "Duplicate", None, None),
    ],
)
def test_vault_status_round_trip(
    vault_status: str,
    status: str,
    readiness: str | None,
    verification: str | None,
) -> None:
    client = OrgClient(
        nodes=[
            {"selected": value, "field": {"name": name}}
            for name, value in (
                ("Readiness", readiness),
                ("Verification", verification),
            )
            if value is not None
        ]
    )
    assert of.read_vault_status(REF, status, client=client) == vault_status
    if readiness is not None and verification is None:
        client.nodes.append({"selected": "Verified", "field": {"name": "Verification"}})
        assert of.read_vault_status(REF, status, client=client) == vault_status


@pytest.mark.parametrize(
    ("status", "expected"),
    [("Done", "Closed"), ("Not planned", "Superseded"), ("Duplicate", "Superseded")],
)
def test_terminal_vault_status_ignores_org_fields(status: str, expected: str) -> None:
    client = OrgClient(
        nodes=[
            {"selected": "Parked", "field": {"name": "Readiness"}},
            {"selected": "Unverified", "field": {"name": "Verification"}},
        ]
    )
    assert of.read_vault_status(REF, status, client=client) == expected


@pytest.mark.parametrize(
    ("status", "readiness", "verification"),
    [
        ("Todo", "Draft", None),
        ("Todo", "Ready", "Unverified"),
        ("Backlog", None, None),
        ("Open", "Draft", None),
        (None, "Draft", None),
    ],
)
def test_unlisted_vault_status_names_issue(
    status: str | None, readiness: str | None, verification: str | None
) -> None:
    client = OrgClient(
        nodes=[
            {"selected": value, "field": {"name": name}}
            for name, value in (
                ("Readiness", readiness),
                ("Verification", verification),
            )
            if value is not None
        ]
    )
    with pytest.raises(of.Refused, match=r"example/demo#7"):
        of.read_vault_status(REF, status, client=client)


def test_queries_use_concrete_fragments_and_distinct_aliases() -> None:
    for kind in ("Text", "Number", "Date", "SingleSelect", "MultiSelect"):
        defined = f"... on IssueField{kind} {{ id name dataType visibility"
        assert defined in of.ORG_FIELDS
        assert f"... on IssueField{kind} {{ name }}" in of.ISSUE_FIELD_VALUES
    assert "... on IssueFieldSingleSelect { id name dataType visibility options" in (
        of.ORG_FIELDS
    )
    assert "selected: name" in of.ISSUE_FIELD_VALUES
    for alias in ("number", "date", "text", "multi"):
        assert f"{alias}: value" in of.ISSUE_FIELD_VALUES
    assert "audience" not in of.ORG_FIELDS
    assert "viewerCanRead" not in of.ISSUE_FIELD_VALUES


def test_two_readers_and_the_partial_update() -> None:
    priority: Json = {"selected": "Low", "field": {"name": "Priority"}}
    owner = OrgClient(
        nodes=[
            priority,
            {"text": "Ready", "field": {"name": "Readiness"}},
            {"number": 12, "field": {"name": "ID"}},
        ]
    )
    guest = OrgClient(nodes=[priority])
    before = of.read_org_fields(REF, client=owner)
    assert before["ID"] == of.OrgFieldValue(12)
    assert set(of.read_org_fields(REF, client=guest)) == {"Priority"}
    of.set_org_fields(REF, {"Priority": "High"}, client=guest)
    assert guest.mutations == [
        {
            "issue": "ISSUE",
            "fields": [{"fieldId": "F_PRIORITY", "singleSelectOptionId": "O_HIGH"}],
        }
    ]
    priority["selected"] = "High"
    assert of.read_org_fields(REF, client=owner) == {
        **before,
        "Priority": of.OrgFieldValue("High"),
    }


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
    of.set_org_fields(REF, COMPLETE_VALUES, create=True, client=client)
    assert len(client.mutations) == 1


def test_multi_select_is_refused_and_not_required() -> None:
    client = OrgClient(declared=[*ORG_FIELDS, TAGS_FIELD])
    with pytest.raises(Refused, match="multi-select"):
        of.set_org_fields(REF, {"Tags": "a"}, client=client)
    of.set_org_fields(REF, COMPLETE_VALUES, create=True, client=client)
    assert len(client.mutations) == 1


def test_incident_has_no_work_type() -> None:
    client = OrgClient(declared=[*ORG_FIELDS, WORK_TYPE], issue_type="Incident")
    of.set_org_fields(REF, COMPLETE_VALUES, create=True, client=client)
    with pytest.raises(Refused, match="Incident"):
        of.set_org_fields(REF, {"Work type": "Build"}, client=client)
    task = OrgClient(declared=[*ORG_FIELDS, WORK_TYPE])
    with pytest.raises(Refused, match=r"missing.*Work type"):
        of.set_org_fields(REF, COMPLETE_VALUES, create=True, client=task)


@pytest.mark.parametrize(
    "values",
    [{"Nope": "x"}, {"Priority": "Urgent"}],
)
def test_unknown_field_or_option_is_refused(values: dict[str, str]) -> None:
    client = OrgClient()
    with pytest.raises(Refused):
        of.set_org_fields(REF, values, client=client)
    assert client.mutations == []


def test_preview_lists_ids_and_visibility_without_mutation() -> None:
    client = OrgClient()
    preview = of.preview_org_fields(REF, {"Priority": "High", "ID": 3}, client=client)
    assert preview == {
        "query": of.SET_ORG_FIELDS,
        "fields": [
            {
                "field": "Priority",
                "field_id": "F_PRIORITY",
                "option_id": "O_HIGH",
                "audience": "RESTRICTED",
            },
            {
                "field": "ID",
                "field_id": "F_ID",
                "option_id": None,
                "audience": "RESTRICTED",
            },
        ],
    }
    assert client.mutations == []


def test_org_field_write_is_audited_and_scanned(
    scans: list[tuple[str, str]], tmp_path: Path
) -> None:
    of.set_org_fields(REF, {"Readiness": "Ready"}, client=OrgClient(), caller="t")
    assert scans == [("Ready", "issue field")]
    (entry,) = (tmp_path / "audit.jsonl").read_text().splitlines()
    assert json.loads(entry)["verb"] == "set_org_fields"


def test_set_org_fields_uses_repo_scoped_app_token_for_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[str], Json | None, dict[str, str] | None]] = []
    token_requests: list[tuple[str, bool]] = []
    app_cred = "example-issues-app"
    monkeypatch.setenv("GH_TOKEN", "caller-login")
    monkeypatch.setenv("GITHUB_TOKEN", "caller-env")

    def fake_write_token(repository: str, *, projects: bool = False) -> str:
        token_requests.append((repository, projects))
        return app_cred

    monkeypatch.setattr(agent_credentials, "issues_write_token", fake_write_token)

    def run(
        argv: list[str], *, env: dict[str, str] | None = None, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        payload = json.loads(str(kwargs["input"]))
        calls.append((argv, payload, env))
        if argv[4] == "/repos/example/demo":
            result: Json = {"visibility": "private", "full_name": "example/demo"}
        elif argv[4] == f"/repos/example/demo/issues/{REF.number}":
            result = {"node_id": "ISSUE", "type": {"name": "Task"}}
        elif argv[4] == "graphql" and payload["query"] == of.ORG_FIELDS:
            result = {"data": {"organization": {"issueFields": {"nodes": ORG_FIELDS}}}}
        else:
            assert argv[4] == "graphql"
            assert payload["query"] == of.SET_ORG_FIELDS
            result = {"data": {"setIssueFieldValue": {"issue": {"id": "ISSUE"}}}}
        return subprocess.CompletedProcess(argv, 0, json.dumps(result))

    monkeypatch.setattr(issue_client.subprocess, "run", run)
    of.set_org_fields(REF, {"Priority": "High"})

    assert len(calls) == 4
    assert all(env is None for _, _, env in calls[:-1])
    assert token_requests == [("example/demo", True)]
    assert calls[-1][1] == {
        "query": of.SET_ORG_FIELDS,
        "variables": {
            "issue": "ISSUE",
            "fields": [{"fieldId": "F_PRIORITY", "singleSelectOptionId": "O_HIGH"}],
        },
    }
    mutation_env = calls[-1][2]
    assert mutation_env is not None
    assert mutation_env["GH_TOKEN"] == app_cred
    assert "GITHUB_TOKEN" not in mutation_env


@pytest.mark.parametrize(
    ("actions", "token", "expected", "vault_calls"),
    [
        ("true", "job-token", "job-token", 0),
        ("true", None, "vault-token", 1),
        (None, "caller-login", "vault-token", 1),
    ],
)
def test_actions_job_token_replaces_the_vault_token(
    actions: str | None,
    token: str | None,
    expected: str,
    vault_calls: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    if actions:
        monkeypatch.setenv("GITHUB_ACTIONS", actions)
    if token:
        monkeypatch.setenv("GH_TOKEN", token)
    vault = Mock(return_value="vault-token")
    monkeypatch.setattr(agent_credentials, "issues_write_token", vault)
    envs: list[object] = []

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        envs.append(kwargs["env"])
        return subprocess.CompletedProcess(argv, 0, "{}")

    monkeypatch.setattr(issue_client.subprocess, "run", run)

    issue_client.GhClient().rest("PATCH", "/repos/example/demo/issues/1", {})

    assert isinstance(envs[0], dict)
    assert envs[0]["GH_TOKEN"] == expected
    assert vault.call_count == vault_calls


@dataclass(frozen=True)
class FieldValue:
    value: str | None
    readable: bool = True


@dataclass
class WorkFields:
    fields: dict[str, FieldValue]
    writes: list[dict[str, str | float]] = field(default_factory=list)

    def read_org_fields(
        self, ref: issues.IssueRef, *, client: issues.Client | None = None
    ) -> dict[str, FieldValue]:
        assert ref == REF
        assert client is not None
        return dict(self.fields)

    def set_org_fields(
        self,
        ref: issues.IssueRef,
        values: Mapping[str, str | float],
        *,
        client: issues.Client | None = None,
    ) -> None:
        assert ref == REF
        assert client is not None
        self.writes.append(dict(values))
        self.fields.update(
            (name, FieldValue(str(value))) for name, value in values.items()
        )


@pytest.mark.parametrize("status", ["Todo", "In progress", "In review"])
@pytest.mark.parametrize("readiness", ["Draft", "Needs info", "Parked", None])
def test_work_status_requires_ready(status: str, readiness: str | None) -> None:
    fields = WorkFields({"Readiness": FieldValue(readiness)})
    with pytest.raises(Refused, match="Readiness must be Ready"):
        of.set_work_field(REF, "Work status", status, fields, client=OrgClient())
    assert fields.writes == []


def test_work_status_refuses_missing_readiness() -> None:
    fields = WorkFields({})
    with pytest.raises(Refused, match="Readiness must be Ready"):
        of.set_work_field(REF, "Work status", "Todo", fields, client=OrgClient())
    assert fields.writes == []


@pytest.mark.parametrize("status", ["Todo", "In progress", "In review"])
def test_defect_status_requires_verified(status: str) -> None:
    fields = WorkFields(
        {"Readiness": FieldValue("Ready"), "Verification": FieldValue("Unverified")}
    )
    client = OrgClient(issue_type="Defect")
    with pytest.raises(Refused, match="Verification must be Verified"):
        of.set_work_field(REF, "Work status", status, fields, client=client)
    assert fields.writes == []

    of.set_work_field(REF, "Verification", "Verified", fields, client=client)
    of.set_work_field(REF, "Work status", status, fields, client=client)
    assert fields.writes == [{"Verification": "Verified"}, {"Work status": status}]


@pytest.mark.parametrize(
    ("current", "readiness", "expected"),
    [
        ("Todo", "Parked", "Backlog"),
        ("Todo", "Ready", "Todo"),
        ("In progress", "Parked", "In progress"),
    ],
)
def test_readiness_updates_work_status(
    current: str, readiness: str, expected: str
) -> None:
    client = OrgClient()
    fields = WorkFields({"Readiness": FieldValue("Ready")})
    of.set_work_field(REF, "Work status", current, fields, client=client)
    of.set_work_field(REF, "Readiness", readiness, fields, client=client)
    assert fields.read_org_fields(REF, client=client) == {
        "Readiness": FieldValue(readiness),
        "Work status": FieldValue(expected),
    }
    update = {"Readiness": readiness}
    if current != expected:
        update["Work status"] = expected
    assert fields.writes == [{"Work status": current}, update]


def test_backlog_move_needs_no_readiness() -> None:
    fields = WorkFields({})
    of.set_work_field(REF, "Work status", "Backlog", fields, client=OrgClient())
    of.set_work_field(REF, "Readiness", "Parked", fields, client=OrgClient())
    assert fields.writes == [{"Work status": "Backlog"}, {"Readiness": "Parked"}]


@pytest.mark.parametrize(
    ("hidden", "field_name", "value"),
    [
        ("Readiness", "Work status", "Todo"),
        ("Verification", "Work status", "Todo"),
        ("Work status", "Readiness", "Parked"),
    ],
)
def test_work_transition_requires_readable_fields(
    hidden: str, field_name: str, value: str
) -> None:
    fields = WorkFields({"Readiness": FieldValue("Ready")})
    fields.fields[hidden] = FieldValue(None, readable=False)
    client = OrgClient(issue_type="Defect")
    with pytest.raises(Refused, match=f"cannot read {hidden}"):
        of.set_work_field(REF, field_name, value, fields, client=client)
    assert fields.writes == []


class _EditClient:
    def __init__(self, records: dict[str, Json], on_get: object = None) -> None:
        self.patched, self.issues, self._on_get = False, records, on_get

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method == "GET":
            if path == "/repos/example/demo":
                return {"full_name": "example/demo", "visibility": "private"}
            if callable(self._on_get):
                self._on_get(path, self.issues)
            return copy.deepcopy(self.issues[path])
        assert method == "PATCH"
        assert payload is not None
        self.patched, cur = True, self.issues[path]
        for k, v in payload.items():
            cur[k] = {"name": v} if k == "type" and isinstance(v, str) else v
        if isinstance(ver := cur.get("version"), int):
            cur["version"] = ver + 1
        return copy.deepcopy(cur)

    def graphql(self, *_a: object, **_kw: object) -> Json:
        return {}


def _edit_client(
    mp: pytest.MonkeyPatch,
    tmp_path: Path,
    records: dict[str, Json],
    on_get: object = None,
) -> _EditClient:
    mp.setenv("TBHBDEV_JOURNAL_DIR", str(tmp_path / "journal"))

    def _lint(_t: str, kind: str) -> object:
        return SimpleNamespace(
            refusals=(Finding("m", "b", "x"),) if kind == "initiative" else ()
        )

    mp.setattr("tbhbdev.content.issue_edit.lint", _lint)
    return _EditClient(records, on_get)


def _defect() -> Json:
    body = (
        "## Outcome\n\nOld.\n\n## Context\n\n```\n## Outcome\n```\n\n"
        '```json tbhbdev-record\n{"version": 1, '
        '"values": {"Severity": "SEV2", "Priority": "P1", "Estimate": null}}\n```\n'
    )
    return {
        "number": 7,
        "title": "Export fails",
        "type": {"name": "Defect"},
        "labels": [{"name": "area:cli"}],
        "assignees": [{"login": "alice"}],
        "version": 1,
        "body": body,
    }


def test_edit_issue_sections_fields_and_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, path = REF, REF.path
    client = _edit_client(monkeypatch, tmp_path, {path: _defect()})
    assert (
        edit_issue(ref, IssueEdit(), client=client, dry_run=True)["changed_keys"] == []
    )
    assert edit_issue(ref, IssueEdit(), client=client)["changed_keys"] == []
    assert edit_issue(ref, IssueEdit(title="Export"), client=client)[
        "changed_keys"
    ] == ["title"]
    dry = edit_issue(
        ref,
        IssueEdit(title="Dry", clear_fields=("Severity",)),
        client=client,
        dry_run=True,
    )
    assert (dry["dry_run"], dry["changed_keys"], dry["proposed_version"]) == (
        True,
        ["body", "title"],
        3,
    )
    res = edit_issue(
        ref,
        IssueEdit(
            sections={"Outcome": "New.", "Notes": "Added."},
            clear_fields=("Severity", "Estimate"),
            expected_version=2,
        ),
        client=client,
    )
    assert res["changed_keys"] == ["body"]
    after = client.issues[path]
    assert all(
        s in str(after["body"])
        for s in (
            "## Outcome\n\nNew.\n\n## Context\n\n```\n## Outcome\n```",
            "## Notes\n\nAdded.",
            '"Priority": "P1"',
        )
    )
    assert "Severity" not in str(after["body"])
    assert "Estimate" not in str(after["body"])
    req_id, pre_req = str(uuid.uuid4()), copy.deepcopy(after)
    patch = IssueEdit(
        title="New", labels=("bug",), assignees=(), fields={"Severity": "SEV1"}
    )
    with issue_journal.IssueJournal().request(req_id):
        edit_issue(ref, patch, client=client)
    assert (after["title"], after["labels"], after["assignees"]) == ("New", ["bug"], [])
    assert '"Severity": "SEV1"' in str(after["body"])
    replay_client = _EditClient({path: pre_req})
    with issue_journal.IssueJournal().request(req_id):
        assert edit_issue(ref, patch, client=replay_client)["version"] == 3
    assert not replay_client.patched


def test_edit_issue_refusals_and_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, path, before = REF, REF.path, _defect()
    for itype, parent in (
        ("UnknownType", None),
        ("Feature", None),
        ("Feature", {"type": {"name": "Task"}}),
        ("Task", {"type": {"name": "Epic"}}),
        ("Initiative", None),
        ("Initiative", {"type": {"name": "Feature"}}),
    ):
        item = copy.deepcopy(before)
        if itype == "Feature" and parent is None:
            item.pop("labels")
        records = {path: item}
        if parent is not None:
            item["parent_issue_url"] = (
                "https://api.github.com/repos/example/demo/issues/2"
            )
            records["/repos/example/demo/issues/2"] = dict(parent)
        client = _edit_client(monkeypatch, tmp_path, records)
        with pytest.raises(Refused):
            edit_issue(ref, IssueEdit(issue_type=itype), client=client)
        assert not client.patched
    task_item = {
        **before,
        "body": "## Task\n\nDo it.\n",
        "parent_issue_url": "https://api.github.com/repos/example/demo/issues/2",
    }
    c_ok = _edit_client(
        monkeypatch,
        tmp_path,
        {
            path: task_item,
            "/repos/example/demo/issues/2": {"type": {"name": "Feature"}},
        },
    )
    assert edit_issue(ref, IssueEdit(issue_type="Task"), client=c_ok, dry_run=True)[
        "changed_keys"
    ] == ["type"]
    c_ver = _edit_client(monkeypatch, tmp_path, {path: copy.deepcopy(before)})
    with pytest.raises(issue_journal.JournalConflict):
        edit_issue(ref, IssueEdit(title="X", expected_version=99), client=c_ver)
    gets = 0

    def race(p: str, store: dict[str, Json]) -> None:
        nonlocal gets
        if p == path and (gets := gets + 1) == 2:
            store[p]["title"], store[p]["version"] = "Second writer won", 2

    racing = _edit_client(
        monkeypatch, tmp_path, {path: copy.deepcopy(before)}, on_get=race
    )
    with pytest.raises(issue_journal.JournalConflict):
        edit_issue(ref, IssueEdit(title="First", expected_version=1), client=racing)
    assert not racing.patched


READY: Json = {"selected": "Ready", "field": {"name": "Readiness"}}
OPTIONS = [{"id": status, "name": status} for status in issues.OPEN_WORK_STATUSES]
WORK_STATUS: Json = {"id": "F_WS", "name": "Work status", "options": OPTIONS}


@dataclass
class TransitionClient:
    issue: Json = field(default_factory=lambda: {"state": "open"})
    fields: list[Json] = field(default_factory=lambda: [WORK_STATUS])
    values: list[Json] = field(default_factory=list)
    comments: list[Json] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method == "GET" and path.startswith(f"{REF.path}/comments"):
            return cast("Json", cast("object", self.comments))
        if method == "POST":
            self.comments.append({"id": 900, **(payload or {})})
            return self.comments[-1]
        if method == "PATCH":
            assert payload == {"state": "open", "state_reason": "reopened"}
            self.issue["state"] = "open"
        repo = {"full_name": "example/demo", "visibility": "private"}
        return {"node_id": "ISSUE", **repo, **self.issue}

    def graphql(self, query: str, variables: Json) -> Json:
        if "issueFields(" in query and variables["owner"] == REF.owner:
            return {"data": {"organization": {"issueFields": {"nodes": self.fields}}}}
        if "issueFieldValues(" in query:
            issue = {"issueFieldValues": {"nodes": self.values}}
            return {"data": {"repository": {"issue": issue}}}
        return {}


def _retry(
    monkeypatch: pytest.MonkeyPatch, failed_step: str, transition: Callable[[], Json]
) -> Json:
    journal = issue_journal.IssueJournal()
    advance = journal.advance

    def crash(
        receipt: issue_journal.IssueReceipt,
        step: str,
        issue_id: str,
        data: dict[str, int | str] | None = None,
    ) -> issue_journal.IssueReceipt:
        if step == failed_step == "add_comment":
            raise RuntimeError(step)
        result = advance(receipt, step, issue_id, data=data)
        if step == failed_step:
            raise RuntimeError(step)
        return result

    with monkeypatch.context() as patch, journal.request("r", expected_revision=0):
        patch.setattr(journal, "advance", crash)
        with pytest.raises(RuntimeError):
            transition()
    with journal.request("r", expected_revision=0):
        return transition()


@pytest.mark.parametrize("failed_step", ["set_work_status", "add_comment"])
def test_move_retries(monkeypatch: pytest.MonkeyPatch, failed_step: str) -> None:
    client = TransitionClient(values=[{}, READY])
    ctx = TransitionContext(actor="Generated-by: agent", client=client)
    result = _retry(
        monkeypatch, failed_step, lambda: issues.move_issue(REF, "Todo", "R", ctx=ctx)
    )
    assert (result["work_status"], len(client.comments)) == ("Todo", 1)


def test_reopen_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TransitionClient(issue={"state": "closed"})
    ctx = TransitionContext(actor="Closed-by: worker/wf-1", client=client)
    result = _retry(
        monkeypatch,
        "add_comment",
        lambda: issues.reopen_issue(REF, reason="Fix", ctx=ctx),
    )
    assert result["state"] == client.issue["state"] == "open"
    assert (result["work_status"], len(client.comments)) == ("Backlog", 1)


def test_move_request_modes() -> None:
    client = TransitionClient()
    for dry_run, key in [(True, None), (False, None), (False, "q1")]:
        ctx = TransitionContext(client=client, dry_run=dry_run, request=(key, 0))
        assert issues.move_issue(REF, "Backlog", "R", ctx=ctx)["dry_run"] == dry_run


def test_transition_refusals() -> None:
    no_option = TransitionClient(fields=[{**WORK_STATUS, "options": []}])
    defect = TransitionClient(issue={"type": {"name": "Defect"}}, values=[READY])
    for status, client, message in [
        ("Backlog", TransitionClient(issue={"state": "closed"}), "closed"),
        ("Done", TransitionClient(), "invalid Work status"),
        ("Backlog", TransitionClient(fields=[]), "no Work status field"),
        ("Todo", no_option, "no option"),
        ("Todo", TransitionClient(), "Readiness must be Ready"),
        ("Todo", defect, "Verification"),
    ]:
        with pytest.raises(Refused, match=message):
            issues.move_issue(REF, status, "R", ctx=TransitionContext(client=client))
    with pytest.raises(Refused, match="already open"):
        issues.reopen_issue(REF, ctx=TransitionContext(client=TransitionClient()))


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


@pytest.mark.parametrize("how", ["move", "close"])
def test_starting_or_closing_a_sub_issue_rolls_up_ready_ancestors(how: str) -> None:
    client = TreeClient()
    _start_task(client, how)
    expected = [(4, "In progress")] if how == "move" else []
    assert client.moves == [*expected, (2, "In progress"), (1, "In progress")]
    assert client.comments[-2:] == [2, 1]


def test_other_moves_do_not_roll_up() -> None:
    client = TreeClient()
    ctx = TransitionContext(client=client)
    issues.move_issue(issues.IssueRef("example", "demo", 4), "In review", "R", ctx=ctx)
    assert client.moves == [(4, "In review")]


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


def test_sub_issues_follow_pages_until_a_short_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(issue_roll_up, "_PAGE_SIZE", 1)
    pages: dict[int, list[Json]] = {1: [{"url": f"{API}/2"}], 2: list[Json]()}
    paths: list[str] = []

    class Pager:
        def rest(self, _method: str, path: str) -> object:
            paths.append(path)
            return pages[int(path.rsplit("=", 1)[1])]

    ref = issues.IssueRef("example", "demo", 1)
    found = issue_roll_up.sub_issues(cast("issue_client.Client", Pager()), ref)
    assert [r.number for r in found] == [2]
    assert len(paths) == 2


@pytest.mark.parametrize(
    ("vault_status", "writes"),
    [
        ("Draft", {"Readiness": "Draft", "Work status": "Backlog"}),
        ("Needs info", {"Readiness": "Needs info", "Work status": "Backlog"}),
        ("Parked", {"Readiness": "Parked", "Work status": "Backlog"}),
        (
            "Unverified",
            {
                "Readiness": "Draft",
                "Verification": "Unverified",
                "Work status": "Backlog",
            },
        ),
    ],
)
def test_backlog_vault_status_writes_matching_fields(
    vault_status: str, writes: dict[str, str]
) -> None:
    fields = WorkFields({"Work status": FieldValue("Todo")})
    client = OrgClient(issue_type="Defect")
    of.write_vault_status(REF, vault_status, fields, client=client)
    assert fields.writes == [writes]


@pytest.mark.parametrize(
    ("vault_status", "work_status"),
    [
        ("Ready", "Todo"),
        ("In progress", "In progress"),
        ("In review", "In review"),
        ("Closed", "Done"),
        ("Superseded", "Not planned"),
    ],
)
def test_work_vault_status_writes_work_status(
    vault_status: str, work_status: str
) -> None:
    fields = WorkFields({"Readiness": FieldValue("Ready")})
    of.write_vault_status(REF, vault_status, fields, client=OrgClient())
    assert fields.writes == [{"Work status": work_status}]


@pytest.mark.parametrize("vault_status", ["Ready", "In progress", "In review"])
def test_vault_status_write_never_makes_ready(vault_status: str) -> None:
    fields = WorkFields({"Readiness": FieldValue("Draft")})
    with pytest.raises(Refused, match="Readiness must be Ready"):
        of.write_vault_status(REF, vault_status, fields, client=OrgClient())
    assert fields.writes == []


def test_unverified_vault_status_needs_a_defect() -> None:
    fields = WorkFields({})
    with pytest.raises(Refused, match="only a Defect"):
        of.write_vault_status(REF, "Unverified", fields, client=OrgClient())
    assert fields.writes == []


def test_parked_refused_while_defect_is_unverified() -> None:
    fields = WorkFields({"Verification": FieldValue("Unverified")})
    with pytest.raises(Refused, match="verify the Defect"):
        of.write_vault_status(REF, "Parked", fields, client=OrgClient())
    assert fields.writes == []


def test_unknown_vault_status_is_refused() -> None:
    with pytest.raises(Refused, match="not a vault status"):
        of.write_vault_status(REF, "Open", WorkFields({}), client=OrgClient())


def test_off_table_issues_lists_rows_outside_the_table() -> None:
    rows = [
        ("a", "Backlog", "Draft", None),
        ("b", "Todo", "Draft", None),
        ("c", "Backlog", "Draft", "Unverified"),
        ("d", "Todo", "Ready", "Unverified"),
        ("e", "Done", "Parked", "Unverified"),
        ("f", None, None, None),
    ]
    assert of.off_table_issues(rows) == ["b", "d", "f"]
