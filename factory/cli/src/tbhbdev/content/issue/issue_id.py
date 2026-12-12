"""Assign a missing organization issue ID with the issues App."""

import re
from contextlib import suppress
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid4

from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue.live_query import _FIELD_VALUES, _NODE, _PAGE, at
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import GitHubClient
    from tbhbdev.support.json import Json

_FIELD = """query($owner: String!) { organization(login: $owner) {
  issueFields(first: 50) { nodes { ... on IssueFieldText { id name } } }
} }"""
_CURRENT = _NODE % (
    "",
    "id updatedAt lastEditedAt issueFieldValues(first: 100)" + _PAGE % _FIELD_VALUES,
)
_SET_ID = """mutation($issue: ID!, $fields: [IssueFieldCreateOrUpdateInput!]!) {
  setIssueFieldValue(input: {issueId: $issue, issueFields: $fields}) {
    issue { id updatedAt lastEditedAt }
    issueFieldValues {
      ... on IssueFieldTextValue { text: value field { ... on IssueFieldText { name } }
      }
    }
  }
}"""
_MARKER = re.compile(r"^<!-- tbhbdev-issue-id:([0-9a-f-]+) -->$", re.MULTILINE)


def issue_uuid(value: object) -> str | None:
    if isinstance(value, str):
        with suppress(ValueError):
            return str(UUID(value.strip()))
    return None


def _id_field(nodes: list[object]) -> object:
    return next((node for node in nodes if at(node, "field", "name") == "ID"), None)


def ensure_issue_id(
    api: GitHubClient, repo: str, node: Json, identifier: str | None
) -> tuple[Json, str]:
    """Recheck the ID under the issues App and return its confirmed value."""
    api.configure(repo)
    with IssueJournal().lock_ids([f"{repo}#{node['number']}"]):
        current = at(
            api.graphql_as_writer(_CURRENT, {"id": node["id"]}), "data", "node"
        )
        page = at(current, "issueFieldValues")
        nodes = cast("list[object] | None", at(page, "nodes"))
        if (
            at(current, "id") != node["id"]
            or at(current, "lastEditedAt") != node.get("lastEditedAt")
            or not isinstance(nodes, list)
            or at(page, "pageInfo", "hasNextPage") is not False
            or at(page, "totalCount") != len(nodes)
            or any(at(item, "field", "name") is None for item in nodes)
        ):
            msg = "cannot verify current issue fields"
            raise Refused(msg)
        if (existing := _id_field(nodes)) is not None:
            if value := issue_uuid(at(existing, "text")):
                return node | cast("Json", current), value
            msg = "organization issue ID is invalid"
            raise Refused(msg)
        organization = api.graphql_as_writer(_FIELD, {"owner": repo.split("/", 1)[0]})
        declared = cast(
            "list[object] | None",
            at(organization, "data", "organization", "issueFields", "nodes"),
        )
        field_id = next(
            (at(item, "id") for item in declared or [] if at(item, "name") == "ID"),
            None,
        )
        if not isinstance(field_id, str):
            msg = "cannot locate the organization's ID field"
            raise Refused(msg)
        marker = _MARKER.search(str(node["body"]))
        value = (
            identifier or (issue_uuid(marker[1]) if marker else None) or str(uuid4())
        )
        result = api.graphql_as_writer(
            _SET_ID,
            {
                "issue": node["id"],
                "fields": [{"fieldId": field_id, "textValue": value}],
            },
        )
    saved = at(result, "data", "setIssueFieldValue")
    issue = at(saved, "issue")
    fields = cast("list[object] | None", at(saved, "issueFieldValues"))
    if at(issue, "id") != node["id"] or at(_id_field(fields or []), "text") != value:
        msg = "GitHub did not confirm the assigned issue ID"
        raise Refused(msg)
    return node | cast("Json", issue), value
