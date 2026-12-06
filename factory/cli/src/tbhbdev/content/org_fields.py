"""Read and set GitHub organization issue fields."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, cast

from tbhbdev.content.issues import (
    Client,
    GhClient,
    IssueRef,
    _audit,
    _check_text,
    _issue_type,
    _visibility,
)
from tbhbdev.content_model import Json, Refused

if TYPE_CHECKING:
    from collections.abc import Mapping

ORG_FIELDS = """query($owner: String!) {
  organization(login: $owner) {
    issueFields(first: 50) {
      nodes { id name dataType audience options { id name } }
    }
  }
}"""
ISSUE_FIELD_VALUES = """query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    issue(number: $number) {
      issueFieldValues(first: 50) {
        nodes { field { id name } viewerCanRead value }
      }
    }
  }
}"""
SET_ORG_FIELDS = """mutation($issue: ID!, $fields: [IssueFieldCreateOrUpdateInput!]!) {
  setIssueFieldValue(input: {issueId: $issue, issueFields: $fields}) {
    issue { id }
  }
}"""
_VALUE_KEYS = {"TEXT": "textValue", "NUMBER": "numberValue", "DATE": "dateValue"}
_INCIDENT_WITHOUT = "Work type"


@dataclass(frozen=True)
class OrgFieldValue:
    """An organization field as one reader sees it.

    `readable` is false when the reader lacks access; `value` is then None
    too, so only `readable` tells that apart from an empty field.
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
    """Read an issue's organization fields as native values by field name."""
    api = client if client is not None else GhClient()
    response = api.graphql(
        ISSUE_FIELD_VALUES,
        {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
    )
    result: dict[str, OrgFieldValue] = {}
    for node in _nodes(response, "repository", "issue", "issueFieldValues", "nodes"):
        name = cast("Json", node["field"])["name"]
        if node.get("viewerCanRead") is True:
            result[cast("str", name)] = OrgFieldValue(
                cast("str | float | None", node["value"])
            )
        else:
            result[cast("str", name)] = OrgFieldValue(None, readable=False)
    return result


def _field_input(spec: Json, value: str | float) -> tuple[Json, str | None]:
    """Return the mutation input for one field and the option ID it selects."""
    name = spec["name"]
    if spec["dataType"] == "SINGLE_SELECT":
        options = cast("list[Json]", spec["options"])
        option = next((item for item in options if item["name"] == value), None)
        if option is None:
            message = f"{name} has no option {value!r}"
            raise Refused(message)
        option_id = cast("str", option["id"])
        return {"fieldId": spec["id"], "singleSelectOptionId": option_id}, option_id
    return {
        "fieldId": spec["id"],
        _VALUE_KEYS[cast("str", spec["dataType"])]: value,
    }, None


def _plan_org_fields(
    api: Client, ref: IssueRef, values: Mapping[str, str | float], *, create: bool
) -> tuple[Json, list[tuple[Json, Json, str | None]]]:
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
    expected = set(declared) - ({_INCIDENT_WITHOUT} if incident else set())
    if create and (missing := sorted(expected - set(values))):
        message = f"missing organization fields: {', '.join(missing)}"
        raise Refused(message)
    repo = f"{ref.owner}/{ref.repo}"
    visibility = _visibility(api, repo)
    for name, value in values.items():
        if declared[name]["dataType"] == "TEXT":
            _check_text(api, str(value), "issue field", visibility, repo=repo)
    chosen = [
        (declared[name], *_field_input(declared[name], value))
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
    """List each field ID, option ID, and audience; send no mutation."""
    api = client if client is not None else GhClient()
    _, chosen = _plan_org_fields(api, ref, values, create=create)
    return {
        "query": SET_ORG_FIELDS,
        "fields": [
            {
                "field": spec["name"],
                "field_id": spec["id"],
                "option_id": option_id,
                "audience": spec["audience"],
            }
            for spec, _, option_id in chosen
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
    api = client if client is not None else GhClient()
    issue, chosen = _plan_org_fields(api, ref, values, create=create)
    api.graphql(
        SET_ORG_FIELDS,
        {"issue": issue["node_id"], "fields": [sent for _, sent, _ in chosen]},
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
        current = adapter.read_org_fields(ref, client=api)
        if _field_value(current, "Readiness") != "Ready":
            message = f"Readiness must be Ready to move to {value}"
            raise Refused(message)
        if (
            _issue_type(api.rest("GET", ref.path)) == "Defect"
            and _field_value(current, "Verification") != "Verified"
        ):
            message = f"Verification must be Verified to move a Defect to {value}"
            raise Refused(message)
    elif field == "Readiness" and value != "Ready":
        current = adapter.read_org_fields(ref, client=api)
        if _field_value(current, "Work status") == "Todo":
            updates["Work status"] = "Backlog"
    adapter.set_org_fields(ref, updates, client=api)
