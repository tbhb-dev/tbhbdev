"""Keep GitHub's native issue status and the Work project's Status in sync."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue.journal import SET_FIELD
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import Client, IssueRef

_PLANNING_STATUSES_QUERY = (
    "query($owner: String!) { organization(login: $owner) "
    "{ planningStatuses(first: 20) { nodes { id name } } } }"
)
_ISSUE_STATUS_QUERY = (
    "query($owner: String!, $repo: String!, $number: Int!) { repository(owner: $owner, "
    "name: $repo) { issue(number: $number) { status { id name } stateReason } } }"
)
_PROJECT_STATUS_QUERY = (
    "query($issue: ID!) { node(id: $issue) { ... on Issue { projectItems(first: 20) "
    '{ nodes { id project { id title field(name: "Status") { ... on '
    "ProjectV2SingleSelectField { id options { id name } } } } "
    'fieldValueByName(name: "Status") { ... on '
    "ProjectV2ItemFieldSingleSelectValue { name } } } } } } }"
)
_WORK_PROJECT = "Work"
_SET_STATUS_MUTATION = (
    "mutation($issue: ID!, $status: ID!) { "
    "setIssueStatus(input: {issueId: $issue, statusId: $status}) { issue { id } } }"
)


@dataclass(frozen=True)
class StatusWrite:
    """The planning status id to set, current status, and expected stateReason."""

    status_id: str
    current: str | None
    expected_reason: str | None = None


def _nodes(response: Json, *path: str) -> object:
    node: object = response.get("data")
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return node


def status_option_id(api: Client, owner: str, status: str) -> str:
    """Return the id of the organization's planning status named status."""
    resp = api.graphql(_PLANNING_STATUSES_QUERY, {"owner": owner})
    nodes = _nodes(resp, "organization", "planningStatuses", "nodes")
    options = cast("list[Json]", nodes) if isinstance(nodes, list) else []
    found = next((o for o in options if o.get("name") == status), None)
    if found is None:
        message = f"organization {owner} has no issue status {status!r}"
        raise Refused(message)
    return cast("str", found["id"])


def read_status_and_reason(api: Client, ref: IssueRef) -> tuple[str | None, str | None]:
    """Return the issue's native status name and GraphQL stateReason."""
    resp = api.graphql(
        _ISSUE_STATUS_QUERY,
        {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
    )
    issue = _nodes(resp, "repository", "issue")
    status = issue.get("status") if isinstance(issue, dict) else None
    name = status.get("name") if isinstance(status, dict) else None
    reason = issue.get("stateReason") if isinstance(issue, dict) else None
    return (
        name if isinstance(name, str) else None,
        reason if isinstance(reason, str) else None,
    )


def read_status(api: Client, ref: IssueRef) -> str | None:
    """Return the name of the issue's native status, or None when it has none."""
    return read_status_and_reason(api, ref)[0]


def set_status(api: Client, issue_node_id: str, status_id: str) -> None:
    """Set the issue's native status."""
    api.graphql(_SET_STATUS_MUTATION, {"issue": issue_node_id, "status": status_id})


def _work_item(api: Client, issue_node_id: str) -> Json:
    resp = api.graphql(_PROJECT_STATUS_QUERY, {"issue": issue_node_id})
    items = _nodes(resp, "node", "projectItems", "nodes")
    for item in cast("list[Json]", items) if isinstance(items, list) else []:
        project = item.get("project")
        if isinstance(project, dict) and project.get("title") == _WORK_PROJECT:
            return item
    return {}


def _project_status(item: Json) -> str | None:
    value = item.get("fieldValueByName")
    name = value.get("name") if isinstance(value, dict) else None
    return name if isinstance(name, str) else None


def read_project_status(api: Client, issue_node_id: str) -> str | None:
    """Return the Status the Work project holds for the issue, or None."""
    return _project_status(_work_item(api, issue_node_id))


def apply_status(
    api: Client,
    ref: IssueRef,
    issue_node_id: str,
    plan: StatusWrite,
    ctx: tuple[str, str],
) -> None:
    """Set and verify native status and Work project Status."""
    status, caller = ctx
    if plan.current != status:
        set_status(api, issue_node_id, plan.status_id)
        _audit(ref, "set_work_status", caller=caller)
    actual_status, actual_reason = read_status_and_reason(api, ref)
    if actual_status != status:
        msg = "GitHub issue read-back failed for Work status"
        raise RuntimeError(msg)
    if plan.expected_reason is not None and actual_reason != plan.expected_reason:
        msg = (
            "GitHub issue read-back failed for state_reason: "
            f"expected {plan.expected_reason}, got {actual_reason}"
        )
        raise RuntimeError(msg)
    item = _work_item(api, issue_node_id)
    if _project_status(item) == status:
        return
    project = cast("Json", item.get("project") or {})
    field = cast("Json", project.get("field") or {})
    options = cast("list[Json]", field.get("options") or [])
    option = next((entry for entry in options if entry["name"] == status), None)
    if option is None:
        msg = f"GitHub issue read-back failed for Work project Status: no {status!r} option"
        raise RuntimeError(msg)
    api.graphql(
        SET_FIELD,
        {
            "project": project["id"],
            "item": item["id"],
            "field": field["id"],
            "value": {"singleSelectOptionId": option["id"]},
        },
    )
    if read_project_status(api, issue_node_id) != status:
        msg = "GitHub issue read-back failed for Work project Status"
        raise RuntimeError(msg)
