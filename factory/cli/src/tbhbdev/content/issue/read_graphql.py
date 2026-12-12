"""GraphQL query builders and missing org ID assignment for live issue reads."""

from contextlib import suppress
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid4

from tbhbdev.content.issue_client import SubprocessError
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content.issue_client import Client
    from tbhbdev.support.json import Json

BASE_ISSUE_FIELDS = (
    "id number title body state issueType { name } updatedAt lastEditedAt"
)
CONNECTION = (
    "page: %s(first: 100, after: $cursor%s) {"
    " nodes { %s } totalCount pageInfo { hasNextPage endCursor } }"
)
REPOSITORY = (
    "query($owner: String!, $name: String!, %s) {"
    " repository(owner: $owner, name: $name) { %s } }"
)
NODE = "query($id: ID!%s) { node(id: $id) { ... on Issue { %s } } }"
_FIELD_TYPES = {
    "Text": "text: value",
    "Number": "number: value",
    "Date": "date: value",
    "SingleSelect": "selected: name",
    "MultiSelect": "multi: value",
}
_FIELD_NAMES = " ".join(f"... on IssueField{kind} {{ name }}" for kind in _FIELD_TYPES)
FIELD_VALUES = " ".join(
    f"... on IssueField{kind}Value {{ {value} field {{ {_FIELD_NAMES} }} }}"
    for kind, value in _FIELD_TYPES.items()
)
FIELD_KEYS = ("text", "number", "date", "selected", "multi")
ENDPOINT = "number repository { nameWithOwner }"
RELATIONS = ("subIssues", "blockedBy", "blocking", "relatesTo")
_ORG_ID_FIELDS_QUERY = (
    "query($owner: String!) { organization(login: $owner) "
    "{ issueFields(first: 50) { nodes { ... on IssueFieldText { id name } } } } }"
)
_SET_ORG_FIELD_MUTATION = (
    "mutation($issue: ID!, $fields: [IssueFieldCreateOrUpdateInput!]!) { "
    "setIssueFieldValue(input: {issueId: $issue, issueFields: $fields}) "
    "{ issue { id } } }"
)


def inline_connection(
    field: str, shape: str, *, first: int = 50, options: str = ""
) -> str:
    """Return a GraphQL selection for an inline connection on an Issue node."""
    return (
        f"{field}(first: {first}{options}) {{ "
        f"nodes {{ {shape} }} totalCount pageInfo {{ hasNextPage endCursor }} }}"
    )


ISSUE_FIELDS = " ".join(
    [
        BASE_ISSUE_FIELDS,
        inline_connection("issueFieldValues", FIELD_VALUES, first=20),
        inline_connection("labels", "name"),
    ]
)


def inline_fields(
    sections: Sequence[str],
    filters: Mapping[str, str] | None = None,
    *,
    extra: Sequence[str] = (),
) -> str:
    """Build the Issue GraphQL field list for the requested sections and filters."""
    parts = [ISSUE_FIELDS]
    active_filters = filters or {}
    if ({"notes", "runs"} & set(sections)) or ({"run", "pr"} & set(active_filters)):
        parts.append(inline_connection("comments", "id body updatedAt"))
    if "relations" in sections:
        parts.append(f"parent {{ {ENDPOINT} }}")
        parts.extend(
            inline_connection(field, ENDPOINT, first=20) for field in RELATIONS
        )
    parts.extend(extra)
    return " ".join(parts)


def at(value: object, *path: str) -> object:
    """Walk nested dicts by key, returning None when any step is missing."""
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def parse_uuid(value: object) -> str | None:
    """Return a canonical UUID string, or None when invalid."""
    if isinstance(value, str):
        with suppress(ValueError):
            return str(UUID(value.strip()))
    return None


def endpoint(value: Json) -> str:
    """Format an issue or PR endpoint node as owner/repo#number."""
    repo = at(value, "repository", "nameWithOwner")
    number = value.get("number")
    return f"{repo}#{number}" if repo and type(number) is int else "restricted"


def matches_filters(row: Json, filters: Mapping[str, str]) -> bool:
    """Return whether a hydrated issue row satisfies every active CLI filter."""
    query = f"{row['title']}\n{row['body']}\n{at(row, 'fields', 'Name') or ''}"
    prs = cast("list[str]", row.get("pull_requests", []))
    values = {
        "state": [row["state"]],
        "type": [row.get("type")],
        "status": [at(row, "fields", "Work status")],
        "priority": [at(row, "fields", "Priority")],
        "label": cast("list[str]", row.get("labels", [])),
        "run": cast("list[str]", row.get("runs", [])),
        "pr": prs + [pr.rpartition("#")[2] for pr in prs],
    }
    return all(
        value.casefold() in query.casefold()
        if key == "query"
        else any(
            value.casefold() == str(candidate).casefold()
            for candidate in values[key]
            if candidate is not None
        )
        for key, value in filters.items()
    )


def resolve_reference(rows: list[Json], reference: str) -> list[Json]:
    """Match rows by UUID, Name, or alias."""
    if identifier := parse_uuid(reference):
        return [
            row
            for row in rows
            if (row.get("id") or parse_uuid(at(row, "fields", "ID"))) == identifier
        ]
    return [
        row
        for row in rows
        if reference == at(row, "fields", "Name")
        or reference in cast("list[str]", at(row, "fields", "aliases") or [])
    ]


def org_id_field(
    fetch: Callable[[str, Json], Json],
    cache: dict[str, str | None],
    owner: str,
) -> str | None:
    """Look up and cache the organization's `ID` text field definition ID."""
    if owner not in cache:
        response = fetch(_ORG_ID_FIELDS_QUERY, {"owner": owner})
        data = response.get("data")
        org = data.get("organization") if isinstance(data, dict) else None
        issue_fields = org.get("issueFields") if isinstance(org, dict) else None
        nodes = issue_fields.get("nodes") if isinstance(issue_fields, dict) else None
        field_id = None
        if isinstance(nodes, list):
            for node in cast("list[object]", nodes):
                if (
                    isinstance(node, dict)
                    and node.get("name") == "ID"
                    and isinstance(node.get("id"), str)
                ):
                    field_id = node["id"]
                    break
        cache[owner] = field_id
    return cache[owner]


def assign_org_id(
    api: Client,
    fetch: Callable[[str, Json], Json],
    cache: dict[str, str | None],
    node_id: object,
    repo: str,
) -> str | None:
    """Assign a new UUID to an issue's `ID` organization field."""
    field_id = org_id_field(fetch, cache, repo.split("/", 1)[0])
    if field_id is None:
        return None
    identifier = str(uuid4())
    configure = getattr(api, "configure", None)
    if callable(configure):
        configure(repo, projects=True)
    try:
        api.graphql(
            _SET_ORG_FIELD_MUTATION,
            {
                "issue": node_id,
                "fields": [{"fieldId": field_id, "textValue": identifier}],
            },
        )
    except OSError, RuntimeError, ValueError, SubprocessError, Refused:
        return None
    return identifier
