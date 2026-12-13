"""Read and set GitHub organization issue fields."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, cast

from tbhbdev.content.issue.link_checks import _issue_type
from tbhbdev.content.issue_client import Client, GitHubClient
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issues import (
    IssueRef,
    _check_text,
    _client,
)
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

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
_BACKLOG_STATUSES = ("Draft", "Needs info", "Parked", "Unverified")
_WORK_STATUS_BY_VAULT = {
    "Ready": "Todo",
    "In progress": "In progress",
    "In review": "In review",
    "Closed": "Done",
    "Superseded": "Not planned",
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
    api = client if client is not None else GitHubClient()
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


def org_field_specs(api: Client, owner: str) -> dict[str, Json]:
    """Read the organization issue field definitions visible to the caller."""
    return {
        cast("str", spec["name"]): spec
        for spec in _nodes(
            api.graphql(ORG_FIELDS, {"owner": owner}),
            "organization",
            "issueFields",
            "nodes",
        )
    }


def _plan_org_fields(
    api: Client, ref: IssueRef, values: Mapping[str, str | float], *, create: bool
) -> tuple[Json, list[tuple[Json, Json]]]:
    declared = org_field_specs(api, ref.owner)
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
    api = client if client is not None else GitHubClient()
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


_GATED_WORK_STATUSES = frozenset({"Todo", "In progress", "In review"})


def check_work_status_gates(
    api: Client,
    ref: IssueRef,
    status: str,
    *,
    issue: Json | None = None,
    current: Mapping[str, _OrgFieldValue] | None = None,
) -> None:
    """Enforce Readiness and Defect Verification for active Work statuses."""
    if status not in _GATED_WORK_STATUSES:
        return
    values = current if current is not None else read_org_fields(ref, client=api)
    if _field_value(values, "Readiness") != "Ready":
        message = f"Readiness must be Ready to move to {status}"
        raise Refused(message)
    issue_obj = issue if issue is not None else api.rest("GET", ref.path)
    if _issue_type(issue_obj) != "Defect":
        return
    if _field_value(values, "Verification") != "Verified":
        message = f"Verification must be Verified to move a Defect to {status}"
        raise Refused(message)


def set_work_field(
    ref: IssueRef,
    field: str,
    value: str,
    adapter: OrgFieldAdapter,
    *,
    client: Client | None = None,
) -> None:
    """Write a workflow field through the adapter with readiness checks."""
    api = client if client is not None else GitHubClient()
    updates: dict[str, str | float] = {field: value}
    if field == "Work status":
        if value in _GATED_WORK_STATUSES:
            check_work_status_gates(
                api, ref, value, current=adapter.read_org_fields(ref, client=api)
            )
    elif field == "Readiness" and value != "Ready":
        current = adapter.read_org_fields(ref, client=api)
        if _field_value(current, "Work status") == "Todo":
            updates["Work status"] = "Backlog"
    adapter.set_org_fields(ref, updates, client=api)


def write_vault_status(
    ref: IssueRef,
    vault_status: str,
    adapter: OrgFieldAdapter,
    *,
    client: Client | None = None,
) -> None:
    """Write a vault status as Status, Readiness, and Verification together.

    Only the check sets Readiness Ready, so Ready, In progress, and In review
    need Readiness already Ready. The write must land on a row of the table.
    """
    api = client if client is not None else GitHubClient()
    if work_status := _WORK_STATUS_BY_VAULT.get(vault_status):
        set_work_field(ref, "Work status", work_status, adapter, client=api)
        return
    if vault_status not in _BACKLOG_STATUSES:
        message = f"{vault_status!r} is not a vault status that can be written"
        raise Refused(message)
    unverified = vault_status == "Unverified"
    updates: dict[str, str | float] = {
        "Readiness": "Draft" if unverified else vault_status,
        "Work status": "Backlog",
    }
    if unverified:
        if _issue_type(api.rest("GET", ref.path)) != "Defect":
            message = "only a Defect can be Unverified"
            raise Refused(message)
        updates["Verification"] = "Unverified"
    elif _field_value(adapter.read_org_fields(ref, client=api), "Verification") == (
        "Unverified"
    ):
        message = f"verify the Defect before writing {vault_status}"
        raise Refused(message)
    adapter.set_org_fields(ref, updates, client=api)


def off_table_issues(
    rows: Iterable[tuple[str, str | None, str | float | None, str | float | None]],
) -> list[str]:
    """List the IDs whose (Status, Readiness, Verification) is not a table row."""
    return [
        issue_id
        for issue_id, status, readiness, verification in rows
        if (status, None, None) not in _VAULT_STATUS_BY_FIELDS
        and (status, readiness, verification) not in _VAULT_STATUS_BY_FIELDS
    ]
