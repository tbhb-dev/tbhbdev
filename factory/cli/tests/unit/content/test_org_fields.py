import copy
import json
import os
import subprocess
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock
lazy from collections.abc import Callable, Mapping
lazy from pathlib import Path

import pytest

from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.content import issue_client, issues
from tbhbdev.content import org_fields as of
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import native_status
from tbhbdev.content.issue import snapshot as snap
from tbhbdev.content.issue.edit import IssueEdit, edit_issue
from tbhbdev.content.issues import TransitionContext
from tbhbdev.content.model import Refused
from tbhbdev.content.vet import Finding
from tbhbdev.testing.builders import snapshot_cases as sc
from tbhbdev.testing.fakes.snapshot_graphql import SnapClient
from tbhbdev.testing.files import read_jsonl
lazy from tbhbdev.support.json import Json

pytestmark = pytest.mark.usefixtures("private_issue_scans")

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


@dataclass
class OrgClient:
    """Serve canned GitHub field data and record mutations."""

    nodes: list[Json] = field(default_factory=list)
    declared: list[Json] = field(default_factory=lambda: list(ORG_FIELDS))
    issue_type: str = "Task"
    mutations: list[Json] = field(default_factory=list)
    native: str | None = None
    status_writes: list[Json] = field(default_factory=list)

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
        if "{ status { id name } }" in query:
            status = {"id": "PS", "name": self.native} if self.native else None
            return {"data": {"repository": {"issue": {"status": status}}}}
        if "planningStatuses" in query:
            nodes = [{"id": f"PS_{n}", "name": n} for n in ("Backlog", "Todo")]
            return {"data": {"organization": {"planningStatuses": {"nodes": nodes}}}}
        if "setIssueStatus" in query:
            self.status_writes.append(variables)
            return {"data": {}}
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


@pytest.mark.parametrize("values", [{"Nope": "x"}, {"Priority": "Urgent"}])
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
    private_issue_scans: list[tuple[str, str]], tmp_path: Path
) -> None:
    of.set_org_fields(REF, {"Readiness": "Ready"}, client=OrgClient(), caller="t")
    assert private_issue_scans == [("Ready", "issue field")]
    (entry,) = read_jsonl(tmp_path / "audit.jsonl")
    assert entry["verb"] == "set_org_fields"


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
    assert all(
        env == {**os.environ, "GH_PROMPT_DISABLED": "1"} for _, _, env in calls[:-1]
    )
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

    issue_client.GitHubClient().rest("PATCH", "/repos/example/demo/issues/1", {})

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
    ("current", "readiness", "moved"),
    [
        ("Todo", "Parked", True),
        ("Todo", "Ready", False),
        ("In progress", "Parked", False),
        (None, "Parked", False),
    ],
)
def test_readiness_moves_todo_status_to_backlog(
    current: str | None, readiness: str, moved: bool
) -> None:
    client = OrgClient(native=current)
    fields = WorkFields({"Readiness": FieldValue("Ready")})
    of.set_work_field(REF, "Readiness", readiness, fields, client=client)
    assert fields.writes == [{"Readiness": readiness}]
    assert client.status_writes == (
        [{"issue": "ISSUE", "status": "PS_Backlog"}] if moved else []
    )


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

    mp.setattr("tbhbdev.content.issue.edit.lint", _lint)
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
PLANNING_STATUSES: list[Json] = [
    {"id": f"PS_{name}", "name": name}
    for name in ("Draft", "Backlog", "Todo", "In progress", "In review", "Done")
]


@dataclass
class TransitionClient:
    issue: Json = field(default_factory=lambda: {"state": "open"})
    statuses: list[Json] = field(default_factory=lambda: list(PLANNING_STATUSES))
    values: list[Json] = field(default_factory=list)
    set_statuses: list[tuple[str, str]] = field(default_factory=list)
    comments: list[Json] = field(default_factory=list)
    status: str | None = None
    patch_state: str = "open"

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method == "GET" and path.startswith(f"{REF.path}/comments"):
            return cast("Json", cast("object", self.comments))
        if method == "POST":
            self.comments.append({"id": 900, **(payload or {})})
            return self.comments[-1]
        if method == "PATCH":
            if payload == {"state": "open", "state_reason": "reopened"}:
                self.issue["state"] = self.patch_state
            elif payload and payload.get("state") == "closed":
                self.issue["state"] = "closed"
                self.status = "Done"
        repo = {"full_name": "example/demo", "visibility": "private"}
        return {"node_id": "ISSUE", **repo, **self.issue}

    def graphql(self, query: str, variables: Json) -> Json:
        if "planningStatuses(" in query and variables["owner"] == REF.owner:
            nodes = {"nodes": self.statuses}
            return {"data": {"organization": {"planningStatuses": nodes}}}
        if "setIssueStatus(" in query:
            status = cast("str", variables["status"])
            self.set_statuses.append((cast("str", variables["issue"]), status))
            self.status = status.removeprefix("PS_")
            return {"data": {"setIssueStatus": {"issue": {"id": variables["issue"]}}}}
        if "issueFieldValues(" in query:
            issue = {"issueFieldValues": {"nodes": self.values}}
            return {"data": {"repository": {"issue": issue}}}
        status_value = (
            None if self.status is None else {"id": "PS", "name": self.status}
        )
        issue = {"status": status_value}
        return {"data": {"repository": {"issue": issue}}}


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
        if step == failed_step:
            raise RuntimeError(step)
        return advance(receipt, step, issue_id, data=data)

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
    assert client.status == "Todo"


@pytest.mark.parametrize(
    "failed_step", ["reopen_issue", "set_work_status", "add_comment"]
)
def test_reopen_retries(monkeypatch: pytest.MonkeyPatch, failed_step: str) -> None:
    client = TransitionClient(issue={"state": "closed"})
    ctx = TransitionContext(actor="Closed-by: worker/wf-1", client=client)
    result = _retry(
        monkeypatch,
        failed_step,
        lambda: issues.reopen_issue(REF, reason="Fix", ctx=ctx),
    )
    assert result["state"] == client.issue["state"] == "open"
    assert (result["work_status"], len(client.comments)) == ("Backlog", 1)
    assert client.status == "Backlog"


def test_reopen_stops_if_github_still_reports_closed() -> None:
    client = TransitionClient(issue={"state": "closed"}, patch_state="closed")
    with pytest.raises(RuntimeError, match="read-back failed for reopened state"):
        issues.reopen_issue(REF, ctx=TransitionContext(client=client))
    assert client.values == client.comments == []
    assert client.status is None


def test_move_request_modes() -> None:
    client = TransitionClient()
    for dry_run, key in [(True, None), (False, None), (False, "q1")]:
        ctx = TransitionContext(client=client, dry_run=dry_run, request=(key, 0))
        assert issues.move_issue(REF, "Backlog", "R", ctx=ctx)["dry_run"] == dry_run


@pytest.mark.parametrize("initial_status", ["Backlog", None], ids=["backlog", "unset"])
def test_move_sets_the_native_issue_status(initial_status: str | None) -> None:
    client = TransitionClient(values=[READY], status=initial_status)
    ctx = TransitionContext(client=client)
    assert issues.move_issue(REF, "In progress", "R", ctx=ctx)["dry_run"] is False
    assert client.status == "In progress"
    assert client.set_statuses == [("ISSUE", "PS_In progress")]


def test_transitions_and_closure_sync_project_status() -> None:
    client = TransitionClient(
        issue={"body": "## Outcome\n\nDone.\n\n## Verification\n\n- Passed\n"},
        values=[READY],
        status="Backlog",
    )
    ctx = TransitionContext(client=client)
    expected = [
        ("Backlog", "Draft"),
        ("Todo", "Ready"),
        ("In progress", "In progress"),
        ("In review", "In review"),
    ]
    for status, vault_status in expected:
        readiness = "Draft" if status == "Backlog" else "Ready"
        client.values = [{"selected": readiness, "field": {"name": "Readiness"}}]
        issues.move_issue(REF, status, f"Move to {status}", ctx=ctx)
        assert native_status.read_status(client, REF) == status
        assert of.read_vault_status(REF, client.status, client=client) == vault_status
    issues.close_issue(REF, "completed", client=client)
    assert client.status == "Done"
    assert of.read_vault_status(REF, client.status, client=client) == "Closed"


def test_defect_without_verified_stays_in_backlog() -> None:
    client = TransitionClient(
        issue={"type": {"name": "Defect"}},
        values=[READY, {"selected": "Unverified", "field": {"name": "Verification"}}],
    )
    with pytest.raises(Refused, match="Verification must be Verified"):
        issues.move_issue(REF, "Todo", "R", ctx=TransitionContext(client=client))
    assert client.set_statuses == []


def test_transition_refusals() -> None:
    no_option = TransitionClient(statuses=[])
    defect = TransitionClient(issue={"type": {"name": "Defect"}}, values=[READY])
    for status, client, message in [
        ("Backlog", TransitionClient(issue={"state": "closed"}), "closed"),
        ("Done", TransitionClient(), "invalid Work status"),
        ("Todo", no_option, "has no issue status 'Todo'"),
        ("Todo", TransitionClient(), "Readiness must be Ready"),
        ("Todo", defect, "Verification"),
    ]:
        with pytest.raises(Refused, match=message):
            issues.move_issue(REF, status, "R", ctx=TransitionContext(client=client))
    with pytest.raises(Refused, match="already open"):
        issues.reopen_issue(REF, ctx=TransitionContext(client=TransitionClient()))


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


_SCOPE = snap.SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
_EV = snap.DeliveryEvent


def test_v1_edit_during_bootstrap_is_replayed_and_published(tmp_path: Path) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "v1.sqlite3", _SCOPE)
    store.bootstrap(
        SnapClient(lambda q, v: sc.v1(store, _EV, q, v)), work_project="PVT_WORK"
    )
    rows = store.list_rows("issue")
    assert [r["address"] for r in rows] == ["tbhb-dev/alpha#1", "tbhb-dev/alpha#2"]
    assert (rows[0]["title"], rows[0]["state"]) == ("Edited", "closed")
    assert len(store.list_rows("repository")) == 1
    work = store.list_rows("work_item")
    assert (work[0]["issue_address"], work[0]["status"]) == ("tbhb-dev/alpha#1", "Todo")


def test_v2_failed_nested_page_publishes_nothing(tmp_path: Path) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "v2.sqlite3", _SCOPE)
    with pytest.raises(Refused, match="nested page"):
        store.bootstrap(SnapClient(sc.v2))
    assert all(store.list_rows(k) == [] for k in ("issue", "repository", "work_item"))


def test_snapshot_nested_page_delete_and_scope_mismatch(tmp_path: Path) -> None:
    db = tmp_path / "s.sqlite3"
    store = snap.IssueSnapshotStore(db, _SCOPE)
    store.bootstrap(SnapClient(lambda q, _v: sc.del_handler(store, _EV, q)))
    assert store.list_rows("issue") == []
    with pytest.raises(Refused, match="outside bootstrap"):
        store.deliver(snap.DeliveryEvent("issue", "delete", "tbhb-dev/alpha#1"))
    with pytest.raises(Refused, match="scope mismatch"):
        snap.IssueSnapshotStore(db, snap.SnapshotScope("other", ("tbhb-dev/alpha",)))


def test_snapshot_scope_validation() -> None:
    for cred, repos, match in [("", ("a/b",), "blank"), ("c", ("bad",), "invalid")]:
        with pytest.raises(Refused, match=match):
            snap.SnapshotScope(cred, repos)


@pytest.mark.parametrize(("repo_resp", "work_resp", "match"), sc.REFUSAL_CASES)
def test_snapshot_bootstrap_refusals(
    tmp_path: Path, repo_resp: Json, work_resp: Json | None, match: str
) -> None:
    store = snap.IssueSnapshotStore(tmp_path / "r.sqlite3", _SCOPE)

    def handler(q: str, _v: Json) -> Json:
        return work_resp if "ProjectV2" in q and work_resp else repo_resp

    wp = "PVT" if work_resp else None
    with pytest.raises(Refused, match=match):
        store.bootstrap(SnapClient(handler), work_project=wp)
