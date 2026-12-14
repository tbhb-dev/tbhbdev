"""Read and set GitHub's native issue status (the organization's planning statuses)."""

from typing import TYPE_CHECKING, cast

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
_SET_STATUS_MUTATION = (
    "mutation($issue: ID!, $status: ID!) { "
    "setIssueStatus(input: {issueId: $issue, statusId: $status}) { issue { id } } }"
)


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
