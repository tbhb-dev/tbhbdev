"""Read and set GitHub organization issue fields."""

import json
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, cast

from tbhbdev.content.issue_client import Client, GhClient
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issue_relationships import _issue_type
from tbhbdev.content.issues import (
    IssueRef,
    _check_text,
    _client,
)
from tbhbdev.content_model import Json, Refused

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

_FIELD_TYPES = (
    "IssueFieldText",
    "IssueFieldNumber",
    "IssueFieldDate",
    "IssueFieldSingleSelect",
    "IssueFieldMultiSelect",
)
_NAMED = " ".join(f"... on {kind} {{ name }}" for kind in _FIELD_TYPES)
_DEFINED = " ".join(
    f"... on {kind} {{ id name dataType visibility"
    + (" options { id name }" if kind == "IssueFieldSingleSelect" else "")
    + " }"
    for kind in _FIELD_TYPES
)
ORG_FIELDS = f"""query($owner: String!) {{
  organization(login: $owner) {{
    issueFields(first: 50) {{
      nodes {{ {_DEFINED} }}
    }}
  }}
}}"""
ISSUE_FIELD_VALUES = f"""query($owner: String!, $repo: String!, $number: Int!) {{
  repository(owner: $owner, name: $repo) {{
    issue(number: $number) {{
      issueFieldValues(first: 50) {{
        nodes {{
          ... on IssueFieldSingleSelectValue {{ selected: name field {{ {_NAMED} }} }}
          ... on IssueFieldNumberValue {{ number: value field {{ {_NAMED} }} }}
          ... on IssueFieldDateValue {{ date: value field {{ {_NAMED} }} }}
          ... on IssueFieldTextValue {{ text: value field {{ {_NAMED} }} }}
          ... on IssueFieldMultiSelectValue {{ multi: value field {{ {_NAMED} }} }}
        }}
      }}
    }}
  }}
}}"""
SET_ORG_FIELDS = """mutation($issue: ID!, $fields: [IssueFieldCreateOrUpdateInput!]!) {
  setIssueFieldValue(input: {issueId: $issue, issueFields: $fields}) {
    issue { id }
  }
}"""
_VALUE_ALIASES = ("selected", "number", "date", "text", "multi")
_VALUE_KEYS = {"TEXT": "textValue", "NUMBER": "numberValue", "DATE": "dateValue"}
_INCIDENT_WITHOUT = "Work type"

# Keys are (project Status, Readiness, Verification). A status-only row takes
# precedence over any organization field values.
_VAULT_STATUS_BY_FIELDS: dict[
    tuple[str | None, str | float | None, str | float | None], str
] = {
    # The importer gives Open and Proposed the same fields as Draft.
    ("Backlog", "Draft", None): "Draft",
    ("Backlog", "Draft", "Verified"): "Draft",
    ("Backlog", "Needs info", None): "Needs info",
    ("Backlog", "Needs info", "Verified"): "Needs info",
    ("Backlog", "Parked", None): "Parked",
    ("Backlog", "Parked", "Verified"): "Parked",
    ("Backlog", "Draft", "Unverified"): "Unverified",
    ("Todo", "Ready", None): "Ready",
    ("Todo", "Ready", "Verified"): "Ready",
    ("In progress", "Ready", None): "In progress",
    ("In progress", "Ready", "Verified"): "In progress",
    ("In review", "Ready", None): "In review",
    ("In review", "Ready", "Verified"): "In review",
    ("Done", None, None): "Closed",
    ("Not planned", None, None): "Superseded",
    ("Duplicate", None, None): "Superseded",
}


@dataclass(frozen=True)
class OrgFieldValue:
    """An organization field as one reader sees it.

    `readable` is true for every value the reader gets back.
    """

    value: str | float | None
    readable: bool = True


def _nodes(response: Json, *path: str) -> list[Json]:
    node: object = response.get("data")
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return cast("list[Json]", node) if isinstance(node, list) else []


def read_org_fields(
    ref: IssueRef, *, client: Client | None = None
) -> dict[str, OrgFieldValue]:
    """Read an issue's organization fields as native values by field name.

    A single select gives its option name, a number a float, a date and text
    their strings, and a multi select GitHub's comma-separated string. GitHub
    returns set values without `viewerCanRead`, so an entry without a returned
    value and field name is omitted: its read access is unknown, and it is
    not the same as an empty text value.
    """
    api = client if client is not None else GhClient()
    response = api.graphql(
        ISSUE_FIELD_VALUES,
        {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
    )
    result: dict[str, OrgFieldValue] = {}
    for node in _nodes(response, "repository", "issue", "issueFieldValues", "nodes"):
        field = node.get("field")
        name = field.get("name") if isinstance(field, dict) else None
        alias = next((a for a in _VALUE_ALIASES if node.get(a) is not None), None)
        if isinstance(name, str) and alias is not None:
            result[name] = OrgFieldValue(cast("str | float", node[alias]))
    return result


def _field_input(spec: Json, value: str | float) -> Json:
    name = spec["name"]
    if spec["dataType"] == "MULTI_SELECT":
        message = f"{name} is a multi-select field, which is not supported"
        raise Refused(message)
    if spec["dataType"] == "SINGLE_SELECT":
        options = cast("list[Json]", spec["options"])
        option = next((item for item in options if item["name"] == value), None)
        if option is None:
            message = f"{name} has no option {value!r}"
            raise Refused(message)
        return {"fieldId": spec["id"], "singleSelectOptionId": option["id"]}
    return {
        "fieldId": spec["id"],
        _VALUE_KEYS[cast("str", spec["dataType"])]: value,
    }


def _plan_org_fields(
    api: Client, ref: IssueRef, values: Mapping[str, str | float], *, create: bool
) -> tuple[Json, list[tuple[Json, Json]]]:
    declared = {
        cast("str", spec["name"]): spec
        for spec in _nodes(
            api.graphql(ORG_FIELDS, {"owner": ref.owner}),
            "organization",
            "issueFields",
            "nodes",
        )
    }
    issue = api.rest("GET", ref.path)
    incident = _issue_type(issue) == "Incident"
    if unknown := sorted(set(values) - set(declared)):
        message = f"unknown organization fields: {', '.join(unknown)}"
        raise Refused(message)
    if incident and _INCIDENT_WITHOUT in values:
        message = f"an Incident has no {_INCIDENT_WITHOUT} field"
        raise Refused(message)
    expected = {
        name for name, spec in declared.items() if spec["dataType"] != "MULTI_SELECT"
    } - ({_INCIDENT_WITHOUT} if incident else set())
    if create and (missing := sorted(expected - set(values))):
        message = f"missing organization fields: {', '.join(missing)}"
        raise Refused(message)
    repo = f"{ref.owner}/{ref.repo}"
    visibility = _visibility(api, repo)
    for name, value in values.items():
        if declared[name]["dataType"] == "TEXT":
            _check_text(api, str(value), "issue field", visibility, repo=repo)
    chosen = [
        (declared[name], _field_input(declared[name], value))
        for name, value in values.items()
    ]
    return issue, chosen


def preview_org_fields(
    ref: IssueRef,
    values: Mapping[str, str | float],
    *,
    create: bool = False,
    client: Client | None = None,
) -> Json:
    """List each field ID, option ID, and audience; send no mutation.

    The audience is GitHub's field visibility, `ALL` or `RESTRICTED`.
    """
    api = client if client is not None else GhClient()
    _, chosen = _plan_org_fields(api, ref, values, create=create)
    return {
        "query": SET_ORG_FIELDS,
        "fields": [
            {
                "field": spec["name"],
                "field_id": spec["id"],
                "option_id": sent.get("singleSelectOptionId"),
                "audience": spec["visibility"],
            }
            for spec, sent in chosen
        ],
    }


def set_org_fields(
    ref: IssueRef,
    values: Mapping[str, str | float],
    *,
    create: bool = False,
    client: Client | None = None,
    caller: str = "tbhbdev",
) -> None:
    """Set organization fields by name, sending only the fields in `values`.

    Field and option IDs are discovered under the caller's identity. With
    `create`, every declared field must be supplied; an Incident has no Work
    type. Project membership is separate: see `add_to_project`.
    """
    api = _client(client, f"{ref.owner}/{ref.repo}")
    issue, chosen = _plan_org_fields(api, ref, values, create=create)
    api.graphql(
        SET_ORG_FIELDS,
        {"issue": issue["node_id"], "fields": [sent for _, sent in chosen]},
    )
    _audit(ref, "set_org_fields", "pass", caller=caller)


class _OrgFieldValue(Protocol):
    @property
    def value(self) -> str | float | None: ...

    @property
    def readable(self) -> bool: ...


class OrgFieldAdapter(Protocol):
    """The organization field operations required by workflow writes."""

    def read_org_fields(
        self, ref: IssueRef, *, client: Client
    ) -> Mapping[str, _OrgFieldValue]: ...

    def set_org_fields(
        self, ref: IssueRef, values: Mapping[str, str | float], *, client: Client
    ) -> None: ...


def _field_value(fields: Mapping[str, _OrgFieldValue], name: str) -> str | float | None:
    field = fields.get(name)
    if field is None:
        return None
    if not field.readable:
        message = f"cannot read {name} for the issue"
        raise Refused(message)
    return field.value


def read_vault_status(
    ref: IssueRef, status: str | None, *, client: Client | None = None
) -> str:
    """Combine the Work project's Status with the issue's organization fields."""
    if terminal := _VAULT_STATUS_BY_FIELDS.get((status, None, None)):
        return terminal
    fields = read_org_fields(ref, client=client)
    readiness = _field_value(fields, "Readiness")
    verification = _field_value(fields, "Verification")
    if vault_status := _VAULT_STATUS_BY_FIELDS.get((status, readiness, verification)):
        return vault_status
    message = (
        f"cannot read vault status for {ref.issue_id} from Status {status!r}, "
        f"Readiness {readiness!r}, and Verification {verification!r}"
    )
    raise Refused(message)


_WORK_STATUS_BY_VAULT_STATUS = {
    "Ready": "Todo",
    "In progress": "In progress",
    "In review": "In review",
}
_BACKLOG_READINESS_STATUSES = frozenset({"Draft", "Needs info", "Parked"})


class _DefaultAdapter:
    def read_org_fields(
        self, ref: IssueRef, *, client: Client
    ) -> Mapping[str, _OrgFieldValue]:
        return read_org_fields(ref, client=client)

    def set_org_fields(
        self, ref: IssueRef, values: Mapping[str, str | float], *, client: Client
    ) -> None:
        set_org_fields(ref, values, client=client)


def _check_ready_to_work(
    api: Client, ref: IssueRef, adapter: OrgFieldAdapter, work_status: str
) -> None:
    current = adapter.read_org_fields(ref, client=api)
    if _field_value(current, "Readiness") != "Ready":
        message = f"Readiness must be Ready to move to {work_status}"
        raise Refused(message)
    if (
        _issue_type(api.rest("GET", ref.path)) == "Defect"
        and _field_value(current, "Verification") != "Verified"
    ):
        message = f"Verification must be Verified to move a Defect to {work_status}"
        raise Refused(message)


def write_vault_status(
    ref: IssueRef,
    vault_status: str,
    adapter: OrgFieldAdapter | None = None,
    *,
    client: Client | None = None,
    dry_run: bool = False,
) -> dict[str, str]:
    """Write the Status, Readiness, and Verification fields for a vault status."""
    api = client if client is not None else GhClient()
    target: OrgFieldAdapter = _DefaultAdapter() if adapter is None else adapter
    if vault_status in _BACKLOG_READINESS_STATUSES:
        updates = {"Work status": "Backlog", "Readiness": vault_status}
    elif vault_status == "Unverified":
        if _issue_type(api.rest("GET", ref.path)) != "Defect":
            message = "Unverified is only valid for Defect issues"
            raise Refused(message)
        updates = {
            "Work status": "Backlog",
            "Readiness": "Draft",
            "Verification": "Unverified",
        }
    elif work_status := _WORK_STATUS_BY_VAULT_STATUS.get(vault_status):
        _check_ready_to_work(api, ref, target, work_status)
        updates = {"Work status": work_status}
    else:
        message = f"cannot write vault status {vault_status!r}"
        raise Refused(message)
    if not dry_run:
        target.set_org_fields(ref, updates, client=api)
    return updates


def find_invalid_vault_status_issues(
    entries: Iterable[Mapping[str, object]],
) -> list[tuple[str, tuple[object, object, object]]]:
    """Return open issue IDs whose (Status, Readiness, Verification) are unlisted."""
    invalid: list[tuple[str, tuple[object, object, object]]] = []
    for entry in entries:
        if entry.get("state", "open") != "open":
            continue
        raw_fields = entry.get("fields")
        fields = (
            cast("dict[str, object]", raw_fields)
            if isinstance(raw_fields, dict)
            else entry
        )
        status = (
            fields.get("Work status")
            if "Work status" in fields
            else fields.get("Status")
        )
        triple = (status, fields.get("Readiness"), fields.get("Verification"))
        if triple not in _VAULT_STATUS_BY_FIELDS:
            invalid.append((str(entry["id"]), triple))
    return invalid


def audit_status_rows(file: Path, prog: str) -> int:
    """List open issues whose (Status, Readiness, Verification) are unlisted."""
    try:
        raw = cast("dict[str, object]", json.loads(file.read_text(encoding="utf-8")))
        raw_issues = cast("list[dict[str, object]]", raw["issues"])
        findings = find_invalid_vault_status_issues(raw_issues)
    except (
        OSError,
        UnicodeError,
        json.JSONDecodeError,
        TypeError,
        ValueError,
        KeyError,
        AttributeError,
    ) as exc:
        print(f"{prog}: cannot read issue statuses: {exc}", file=sys.stderr)
        return 2
    for issue_id, (status, readiness, verification) in findings:
        print(
            f"{issue_id}: Status={status!r}, "
            f"Readiness={readiness!r}, Verification={verification!r}"
        )
    return 1 if findings else 0


def set_work_field(
    ref: IssueRef,
    field: str,
    value: str,
    adapter: OrgFieldAdapter,
    *,
    client: Client | None = None,
) -> None:
    """Write a workflow field through the adapter with readiness checks."""
    api = client if client is not None else GhClient()
    updates: dict[str, str | float] = {field: value}
    if field == "Work status" and value in {"Todo", "In progress", "In review"}:
        _check_ready_to_work(api, ref, adapter, value)
    elif field == "Readiness" and value != "Ready":
        current = adapter.read_org_fields(ref, client=api)
        if _field_value(current, "Work status") == "Todo":
            updates["Work status"] = "Backlog"
    adapter.set_org_fields(ref, updates, client=api)
