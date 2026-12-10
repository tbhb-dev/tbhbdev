"""Validate project visibility and attach issues to GitHub projects."""

from typing import TYPE_CHECKING

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.model import Refused
from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type ProjectFields = Mapping[str, Json]

_PROJECT_VISIBILITY = """query($project: ID!) {
  node(id: $project) { ... on ProjectV2 { id public } }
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
        issue_journal.write_project(ref, project, fields, (api, caller, _audit), state)
    return None
