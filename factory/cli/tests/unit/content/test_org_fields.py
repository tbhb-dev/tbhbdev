import json
from dataclasses import dataclass, field
from typing import cast, override
lazy from collections.abc import Mapping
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
        "visibility": "RESTRICTED",
        "options": [{"id": "O_HIGH", "name": "High"}, {"id": "O_LOW", "name": "Low"}],
    },
    {
        "id": "F_READY",
        "name": "Readiness",
        "dataType": "TEXT",
        "visibility": "ALL",
        "options": [],
    },
    {
        "id": "F_ID",
        "name": "ID",
        "dataType": "NUMBER",
        "visibility": "RESTRICTED",
        "options": [],
    },
]
DATE_FIELD: Json = {
    "id": "F_DUE",
    "name": "Due",
    "dataType": "DATE",
    "visibility": "ALL",
}
TAGS_FIELD: Json = {
    "id": "F_TAGS",
    "name": "Tags",
    "dataType": "MULTI_SELECT",
    "visibility": "ALL",
}
WORK_TYPE: Json = {
    "id": "F_WORK",
    "name": "Work type",
    "dataType": "SINGLE_SELECT",
    "visibility": "RESTRICTED",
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

    def value_node(self, item: Json) -> Json | None:
        """Shape one stored value like GitHub: typed alias plus field name."""
        name = str(item["name"])
        value = self.values.get(name)
        if value is None or name in self.hidden:
            return None
        alias = {
            "SINGLE_SELECT": "selected",
            "NUMBER": "number",
            "DATE": "date",
            "TEXT": "text",
            "MULTI_SELECT": "multi",
        }[str(item["dataType"])]
        return {alias: value, "field": {"name": name}}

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
                node
                for item in self.declared
                if (node := self.value_node(item)) is not None
            ]
            return {
                "data": {
                    "repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}
                }
            }
        assert query == of.SET_ORG_FIELDS
        self.mutations.append(variables)
        return {"data": {}}


def test_org_fields_read_returns_each_value_kind() -> None:
    reader = OrgClient(
        values={
            "Priority": "High",
            "Readiness": "",
            "ID": 12.5,
            "Due": "2026-01-02",
            "Tags": "a,b",
        },
        declared=[*ORG_FIELDS, DATE_FIELD, TAGS_FIELD],
    )
    assert of.read_org_fields(REF, client=reader) == {
        "Priority": of.OrgFieldValue("High"),
        "Readiness": of.OrgFieldValue(""),
        "ID": of.OrgFieldValue(12.5),
        "Due": of.OrgFieldValue("2026-01-02"),
        "Tags": of.OrgFieldValue("a,b"),
    }


def test_org_fields_read_omits_entries_without_value_or_name() -> None:
    class Odd(OrgClient):
        @override
        def graphql(self, query: str, variables: Json) -> Json:
            if query != of.ISSUE_FIELD_VALUES:
                return super().graphql(query, variables)
            nodes: list[Json] = [{"text": "x"}, {"text": "y", "field": {}}, {}]
            nodes.append({"text": None, "field": {"name": "Readiness"}})
            nodes.append({"text": "", "field": {"name": "Empty"}})
            issue = {"issueFieldValues": {"nodes": nodes}}
            return {"data": {"repository": {"issue": issue}}}

    assert of.read_org_fields(REF, client=Odd()) == {"Empty": of.OrgFieldValue("")}


def test_queries_use_concrete_fragments_and_distinct_aliases() -> None:
    for kind in ("Text", "Number", "Date", "SingleSelect", "MultiSelect"):
        defined = f"... on IssueField{kind} {{ id name dataType visibility"
        assert defined in of.ORG_FIELDS
        assert f"... on IssueField{kind} {{ name }}" in of.ISSUE_FIELD_VALUES
    assert "... on IssueFieldSingleSelect { id name dataType visibility options" in (
        of.ORG_FIELDS
    )
    for alias in ("selected: name", "number: value", "date: value", "text: value"):
        assert alias in of.ISSUE_FIELD_VALUES
    assert "multi: value" in of.ISSUE_FIELD_VALUES
    assert "audience" not in of.ORG_FIELDS
    assert "viewerCanRead" not in of.ISSUE_FIELD_VALUES


def test_two_readers_and_the_partial_update() -> None:
    owner = OrgClient()
    guest = OrgClient(hidden=frozenset({"Readiness", "ID"}))
    assert of.read_org_fields(REF, client=owner)["ID"] == of.OrgFieldValue(12)
    assert "ID" not in of.read_org_fields(REF, client=guest)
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


def test_multi_select_is_refused_and_not_required() -> None:
    client = OrgClient(declared=[*ORG_FIELDS, TAGS_FIELD])
    with pytest.raises(Refused, match="multi-select"):
        of.set_org_fields(REF, {"Tags": "a"}, client=client)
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
    assert [e["verb"] for e in audit(tmp_path)] == ["set_org_fields"]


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
