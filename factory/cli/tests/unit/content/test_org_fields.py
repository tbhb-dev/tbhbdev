import json
from dataclasses import dataclass, field
from typing import cast
lazy from pathlib import Path

import pytest

from tbhbdev.content import issues
from tbhbdev.content import org_fields as of
from tbhbdev.content_model import Json, Refused

REF = issues.IssueRef("example", "demo", 7)

ORG_FIELDS: list[Json] = [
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
WORK_TYPE: Json = {
    "id": "F_WORK",
    "name": "Work type",
    "dataType": "SINGLE_SELECT",
    "audience": "ORGANIZATION",
    "options": [{"id": "O_BUILD", "name": "Build"}],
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


def audit(tmp_path: Path) -> list[Json]:
    return [
        json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()
    ]


@dataclass
class OrgClient:
    """An issue with stored field values; `hidden` names are unreadable here."""

    values: dict[str, object] = field(
        default_factory=lambda: {"Priority": "Low", "Readiness": "Ready", "ID": 12}
    )
    declared: list[Json] = field(default_factory=lambda: list(ORG_FIELDS))
    hidden: frozenset[str] = frozenset()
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
    sent = cast("list[Json]", request["fields"])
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
