"""Validate project visibility and attach issues to GitHub projects."""

import json
from contextlib import suppress
from subprocess import CalledProcessError  # nosec B404
from typing import TYPE_CHECKING, cast

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.model import Refused
from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

type ProjectFields = Mapping[str, Json]

_PROJECT_VISIBILITY = """query($project: ID!) {
  node(id: $project) { ... on ProjectV2 { id public } }
}"""
_PROJECT_ITEMS = """query($content: ID!, $cursor: String) {
  node(id: $content) {
    ... on Issue {
      projectItems(first: 100, after: $cursor, includeArchived: true) {
        nodes { id project { id } }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}"""


def check_project_fields(
    api: Client, project: str, fields: ProjectFields, *, check_text: CheckText
) -> None:
    """Scan project text fields against the target project's visibility."""
    response = api.graphql(_PROJECT_VISIBILITY, {"project": project})
    data = response.get("data")
    node = data.get("node") if isinstance(data, dict) else None
    record = node if isinstance(node, dict) else {}
    public = record.get("public")
    if record.get("id") != project or not isinstance(public, bool):
        message = "cannot confirm issue project visibility"
        raise Refused(message)
    visibility = "PUBLIC" if public else "PRIVATE"
    for field in fields.values():
        if isinstance(value := field.get("text"), str):
            check_text(api, value, "issue project field", visibility)


def add_to_project(
    ref: IssueRef,
    project: str,
    fields: ProjectFields | None,
    context: tuple[Client, str, CheckText],
    *,
    dry_run: bool = False,
) -> Json | None:
    """Attach an issue to a project node ID and set field values."""
    api, caller, check_text = context

    def validate(_pending: Sequence[str]) -> None:
        if fields:
            check_project_fields(api, project, fields, check_text=check_text)

    steps = issue_journal.project_steps(fields)
    if dry_run:
        validate(steps)
        issue = api.rest("GET", ref.path)
        return issue_journal.project_preview(project, issue["node_id"], fields)
    inputs: Json = {"project": project, "fields": dict(fields or {})}
    with issue_journal.write_request(
        (ref,), "add_to_project", inputs, steps, validate
    ) as state:
        write_project(ref, project, fields, (api, caller, _audit), state)
    return None


def _adopt_project_item(
    api: Client, project: str, content: object, error: CalledProcessError
) -> str:
    errors: list[Json] = []
    with suppress(json.JSONDecodeError):
        payload: object = json.loads(error.stdout or "{}")
        if isinstance(payload, dict):
            errors = cast("list[Json]", payload.get("errors", []))
    if not any(entry.get("type") == "UNPROCESSABLE" for entry in errors):
        raise error

    page_info: Json = {"hasNextPage": True, "endCursor": None}
    while page_info.get("hasNextPage"):
        response = api.graphql(
            _PROJECT_ITEMS, {"content": content, "cursor": page_info["endCursor"]}
        )
        node = cast("Json | None", cast("Json", response["data"])["node"]) or {}
        items = cast("Json", node.get("projectItems", {}))
        for item in cast("list[Json | None]", items.get("nodes", [])):
            if item is not None and cast("Json", item["project"])["id"] == project:
                return cast("str", item["id"])
        page_info = cast("Json", items.get("pageInfo", {}))
    raise error


def write_project(
    ref: IssueRef,
    project: str,
    fields: Mapping[str, Json] | None,
    ops: tuple[Client, str, Callable[..., None]],
    state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None = None,
) -> None:
    """Add or reuse a project item and set fields, skipping completed steps."""
    api, caller, audit = ops
    journal, receipt = state or (None, None)
    if receipt is not None and "add_to_project" in receipt.completed_steps:
        item_id = receipt.data["project_item_id"]
    else:
        content = api.rest("GET", ref.path)["node_id"]
        try:
            response = api.graphql(
                issue_journal.ADD_ITEM, {"project": project, "content": content}
            )
        except CalledProcessError as exc:
            item_id = _adopt_project_item(api, project, content, exc)
        else:
            data = cast("Json", response["data"])
            added = cast("Json", data["addProjectV2ItemById"])
            item_id = cast("str", cast("Json", added["item"])["id"])
        audit(ref, "add_to_project", caller=caller)
        if state is not None:
            receipt = state[0].advance(
                state[1],
                "add_to_project",
                ref.issue_id,
                data={"project_item_id": item_id},
            )
    for field_id, value in (fields or {}).items():
        variables: Json = {
            "project": project,
            "item": item_id,
            "field": field_id,
            "value": value,
        }
        step = f"set_project_field:{field_id}"
        if receipt is not None and step in receipt.completed_steps:
            continue
        api.graphql(issue_journal.SET_FIELD, variables)
        audit(ref, "set_project_field", caller=caller)
        if journal is not None and receipt is not None:
            receipt = journal.advance(receipt, step, ref.issue_id)
