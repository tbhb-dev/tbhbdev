"""Keep GitHub's native issue status and the Work project Status in sync."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue.journal import SET_FIELD
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import Client, IssueRef

STEP = "set_work_status"
_PLANNING_STATUSES_QUERY = (
    "query($owner: String!) { organization(login: $owner) "
    "{ planningStatuses(first: 20) { nodes { id name } } } }"
)
_ISSUE_STATUS_QUERY = (
    "query($owner: String!, $repo: String!, $number: Int!) { repository(owner: $owner, "
    "name: $repo) { issue(number: $number) { status { id name } } } }"
)
_PROJECT_STATUS_QUERY = """query($issue: ID!, $cursor: String) {
  node(id: $issue) { ... on Issue {
    projectItems(first: 100, after: $cursor, includeArchived: true) {
      nodes {
        id
        project {
          id title owner { ... on Organization { login } }
          field(name: "Status") { ... on ProjectV2SingleSelectField {
            id options { id name }
          } }
        }
        fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue {
          name
        } }
      }
      pageInfo { hasNextPage endCursor }
    }
  } }
}"""
_WORK_PROJECT = "Work"
_PROJECT_READ_FAILURE = "GitHub issue read-back failed for Work project Status"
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
    """Set the issue's native planning status."""
    api.graphql(_SET_STATUS_MUTATION, {"issue": issue_node_id, "status": status_id})


def _work_item(api: Client, ref: IssueRef, issue_node_id: str) -> Json:
    cursor: object = None
    work_project = (_WORK_PROJECT, ref.owner.casefold())
    while True:
        resp = api.graphql(
            _PROJECT_STATUS_QUERY, {"issue": issue_node_id, "cursor": cursor}
        )
        items = cast("Json", _nodes(resp, "node", "projectItems") or {})
        for node in cast("list[Json | None]", items.get("nodes") or []):
            item = node or {}
            project = cast("Json", item.get("project") or {})
            owner = cast("Json", project.get("owner") or {})
            if (
                project.get("title"),
                str(owner.get("login", "")).casefold(),
            ) == work_project:
                return item
        page = cast("Json", items.get("pageInfo") or {})
        cursor = page.get("endCursor")
        if not (page.get("hasNextPage") and cursor):
            raise RuntimeError(_PROJECT_READ_FAILURE)


def _project_value(item: Json) -> object:
    return cast("Json", item.get("fieldValueByName") or {}).get("name")


def apply_status(
    api: Client,
    ref: IssueRef,
    issue_node_id: str,
    plan: StatusWrite,
    ctx: tuple[str, str],
) -> None:
    """Write and verify both status fields, skipping writes already applied."""
    status, caller = ctx
    if plan.current != status:
        set_status(api, issue_node_id, plan.status_id)
        _audit(ref, STEP, caller=caller)
    if read_status(api, ref) != status:
        msg = "GitHub issue read-back failed for Work status"
        raise RuntimeError(msg)
    item = _work_item(api, ref, issue_node_id)
    if _project_value(item) == status:
        return
    project = cast("Json", item["project"])
    status_field = cast("Json", project.get("field") or {})
    options = cast("list[Json]", status_field.get("options") or [])
    option = next((value for value in options if value["name"] == status), None)
    if option is None:
        message = f"the Work project has no Status option {status!r}"
        raise RuntimeError(message)
    api.graphql(
        SET_FIELD,
        {
            "project": project["id"],
            "item": item["id"],
            "field": status_field["id"],
            "value": {"singleSelectOptionId": option["id"]},
        },
    )
    _audit(ref, "set_project_field", caller=caller)
    if _project_value(_work_item(api, ref, issue_node_id)) != status:
        raise RuntimeError(_PROJECT_READ_FAILURE)


def plan_status(api: Client, ref: IssueRef, status: str) -> StatusWrite:
    """Look up the status id and read the issue's current native status."""
    return StatusWrite(status_option_id(api, ref.owner, status), read_status(api, ref))
