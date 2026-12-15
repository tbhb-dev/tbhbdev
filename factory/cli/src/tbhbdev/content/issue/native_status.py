"""Read and set GitHub's native issue status (the organization's planning statuses)."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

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
    "name: $repo) { issue(number: $number) { status { id name } } } }"
)
_PROJECT_STATUS_QUERY = (
    "query($issue: ID!) { node(id: $issue) { ... on Issue { projectItems(first: 20) "
    '{ nodes { project { title } fieldValueByName(name: "Status") { ... on '
    "ProjectV2ItemFieldSingleSelectValue { name } } } } } } }"
)
_WORK_PROJECT = "Work"
_SET_STATUS_MUTATION = (
    "mutation($issue: ID!, $status: ID!) { "
    "setIssueStatus(input: {issueId: $issue, statusId: $status}) { issue { id } } }"
)


@dataclass(frozen=True)
class StatusWrite:
    """The planning status id to set and the status the issue holds now."""

    status_id: str
    current: str | None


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


def read_status(api: Client, ref: IssueRef) -> str | None:
    """Return the name of the issue's native status, or None when it has none."""
    resp = api.graphql(
        _ISSUE_STATUS_QUERY,
        {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
    )
    status = _nodes(resp, "repository", "issue", "status")
    name = status.get("name") if isinstance(status, dict) else None
    return name if isinstance(name, str) else None


def set_status(api: Client, issue_node_id: str, status_id: str) -> None:
    """Set the issue's native status; the Work project Status syncs from it."""
    api.graphql(_SET_STATUS_MUTATION, {"issue": issue_node_id, "status": status_id})


def read_project_status(api: Client, issue_node_id: str) -> tuple[bool, str | None]:
    """Return whether the issue is in Work and its Work project Status."""
    resp = api.graphql(_PROJECT_STATUS_QUERY, {"issue": issue_node_id})
    items = _nodes(resp, "node", "projectItems", "nodes")
    if not isinstance(items, list):
        return True, None
    for item in cast("list[Json]", items):
        project, value = item.get("project"), item.get("fieldValueByName")
        if isinstance(project, dict) and project.get("title") == _WORK_PROJECT:
            name = value.get("name") if isinstance(value, dict) else None
            return True, name if isinstance(name, str) else None
    return False, None


def apply_status(
    api: Client,
    ref: IssueRef,
    issue_node_id: str,
    plan: StatusWrite,
    ctx: tuple[str, str],
) -> None:
    """Set the native status unless it holds, then fail if GitHub reads another."""
    status, caller = ctx
    if plan.current != status:
        set_status(api, issue_node_id, plan.status_id)
        _audit(ref, "set_work_status", caller=caller)
    if read_status(api, ref) != status:
        msg = "GitHub issue read-back failed for Work status"
        raise RuntimeError(msg)


def plan_status(api: Client, ref: IssueRef, status: str) -> StatusWrite:
    """Look up the status id and read the issue's current native status."""
    return StatusWrite(status_option_id(api, ref.owner, status), read_status(api, ref))
