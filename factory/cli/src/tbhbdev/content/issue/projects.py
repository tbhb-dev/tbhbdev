"""Validate project visibility and attach issues to GitHub projects."""

from typing import TYPE_CHECKING, cast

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
_WORK_QUERY = (
    "query($owner: String!) { organization(login: $owner) { projectsV2(first: 20, "
    'query: "Work") { nodes { id title fields(first: 50) { nodes { ... on '
    "ProjectV2SingleSelectField { id name options { id name } } } } } } } }"
)
_WORK_STATUS_QUERY = """query($issue: ID!, $cursor: String) {
  node(id: $issue) { ... on Issue {
    projectItems(first: 100, after: $cursor) {
      nodes {
        project { title owner { ... on Organization { login } } }
        fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue {
          name
        } }
      }
      pageInfo { hasNextPage endCursor }
    }
  } }
}"""


def work_status_target(api: Client, owner: str, status: str) -> tuple[str, ProjectFields]:
    """Find the Work project and its matching Status option."""
    data = cast("Json", api.graphql(_WORK_QUERY, {"owner": owner})["data"])
    found = cast("Json", cast("Json", data["organization"])["projectsV2"])
    project = next(
        (n for n in cast("list[Json]", found["nodes"]) if n["title"] == "Work"), None
    )
    if project is None:
        msg = f"{owner} has no Work project"
        raise Refused(msg)
    for field in cast("list[Json]", cast("Json", project["fields"])["nodes"]):
        if field.get("name") == "Status":
            for option in cast("list[Json]", field.get("options") or []):
                if option["name"] == status:
                    value: Json = {"singleSelectOptionId": option["id"]}
                    return cast("str", project["id"]), {cast("str", field["id"]): value}
    msg = f"the Work project has no Status option {status}"
    raise Refused(msg)


def read_work_status(api: Client, owner: str, issue: object) -> str | None:
    """Read Status on the issue's item in its organization's Work project."""
    variables: Json = {"issue": issue, "cursor": None}
    while True:
        data = cast("Json", api.graphql(_WORK_STATUS_QUERY, variables)["data"])
        items = cast("Json", cast("Json", data["node"])["projectItems"])
        for item in cast("list[Json]", items["nodes"]):
            project = cast("Json", item["project"])
            login = cast("Json", project["owner"]).get("login")
            if project["title"] == "Work" and login == owner:
                value = cast("Json", item["fieldValueByName"] or {})
                return cast("str | None", value.get("name"))
        page_info = cast("Json", items["pageInfo"])
        if not page_info["hasNextPage"]:
            return None
        variables["cursor"] = page_info["endCursor"]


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
