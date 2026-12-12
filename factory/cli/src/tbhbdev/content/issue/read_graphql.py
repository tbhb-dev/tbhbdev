"""GraphQL query helpers and missing org ID assignment."""

from contextlib import suppress
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid4

from tbhbdev.content.issue_client import SubprocessError
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.content.issue_client import Client
    from tbhbdev.support.json import Json

_FIELD_TYPES = {
    "Text": "text: value",
    "Number": "number: value",
    "Date": "date: value",
    "SingleSelect": "selected: name",
    "MultiSelect": "multi: value",
}
_FIELD_NAMES = " ".join(f"... on IssueField{k} {{ name }}" for k in _FIELD_TYPES)
FIELD_VALUES = " ".join(
    f"... on IssueField{k}Value {{ {v} field {{ {_FIELD_NAMES} }} }}"
    for k, v in _FIELD_TYPES.items()
)
ENDPOINT = "number repository { nameWithOwner }"
RELATIONS = ("subIssues", "blockedBy", "blocking", "relatesTo")
_ORG_FIELDS = (
    "query($owner: String!) { organization(login: $owner) "
    "{ issueFields(first: 50) { nodes { ... on IssueFieldText { id name } } } } }"
)
_SET_FIELD = (
    "mutation($issue: ID!, $fields: [IssueFieldCreateOrUpdateInput!]!) { "
    "setIssueFieldValue(input: {issueId: $issue, issueFields: $fields}) "
    "{ issue { id } } }"
)


def inline_connection(
    field: str, shape: str, *, first: int = 50, options: str = ""
) -> str:
    """Return a GraphQL selection for an inline connection on an Issue node."""
    page = f"nodes {{ {shape} }} totalCount pageInfo {{ hasNextPage endCursor }}"
    return f"{field}(first: {first}{options}) {{ {page} }}"


ISSUE_FIELDS = " ".join(
    [
        "id number title body state issueType { name } updatedAt lastEditedAt",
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
    if ({"notes", "runs"} & set(sections)) or ({"run", "pr"} & set(filters or {})):
        parts.append(inline_connection("comments", "id body updatedAt"))
    if "relations" in sections:
        parts.append(f"parent {{ {ENDPOINT} }}")
        parts.extend(inline_connection(f, ENDPOINT, first=20) for f in RELATIONS)
    return " ".join([*parts, *extra])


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
            value.casefold() == str(c).casefold() for c in values[key] if c is not None
        )
        for key, value in filters.items()
    )


def resolve_reference(rows: list[Json], reference: str) -> list[Json]:
    """Match rows by UUID, Name, or alias."""
    if identifier := parse_uuid(reference):
        return [
            r
            for r in rows
            if (r.get("id") or parse_uuid(at(r, "fields", "ID"))) == identifier
        ]
    return [
        r
        for r in rows
        if reference == at(r, "fields", "Name")
        or reference in cast("list[str]", at(r, "fields", "aliases") or [])
    ]


def endpoint(value: Json) -> str:
    """Format an issue or PR endpoint node as owner/repo#number."""
    repo = at(value, "repository", "nameWithOwner")
    number = value.get("number")
    return f"{repo}#{number}" if repo and type(number) is int else "restricted"


def view_issue(rows: list[Json], problems: list[str], ref: object) -> Json | None:
    """Return the single viewed issue, or raise Refused when missing or ambiguous."""
    if len(rows) == 1 or (not rows and problems):
        return next(iter(rows), None)
    addrs = ", ".join(str(row["address"]) for row in rows)
    raise Refused(
        f"ambiguous alias {ref}: {addrs}" if rows else f"issue {ref} not found"
    )


def assign_org_id(
    api: Client,
    fetch: Callable[[str, Json], Json],
    cache: dict[str, str | None],
    node_id: object,
    repo: str,
) -> str | None:
    """Assign a new UUID to an issue's `ID` organization field."""
    owner = repo.split("/", 1)[0]
    if owner not in cache:
        resp = fetch(_ORG_FIELDS, {"owner": owner})
        nodes = (
            (resp.get("data") or {})
            .get("organization", {})
            .get("issueFields", {})
            .get("nodes")
        )
        cache[owner] = next(
            (
                n["id"]
                for n in (
                    cast("list[object]", nodes) if isinstance(nodes, list) else []
                )
                if isinstance(n, dict)
                and n.get("name") == "ID"
                and isinstance(n.get("id"), str)
            ),
            None,
        )
    if (field_id := cache[owner]) is None:
        return None
    identifier = str(uuid4())
    if callable(configure := getattr(api, "configure", None)):
        configure(repo, projects=True)
    try:
        api.graphql(
            _SET_FIELD,
            {
                "issue": node_id,
                "fields": [{"fieldId": field_id, "textValue": identifier}],
            },
        )
    except OSError, RuntimeError, ValueError, SubprocessError, Refused:
        return None
    return identifier
