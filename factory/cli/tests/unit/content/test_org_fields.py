import json
import subprocess
from dataclasses import dataclass, field
lazy from pathlib import Path

import pytest

from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.content import issue_client, issues
from tbhbdev.content import org_fields as of
from tbhbdev.content_model import Json, Refused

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
