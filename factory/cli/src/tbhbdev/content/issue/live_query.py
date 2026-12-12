"""GraphQL selections for live issue inventory reads."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping


_ISSUE_FIELDS = "id number title body state issueType { name } updatedAt lastEditedAt"
_PAGE = " { nodes { %s } totalCount pageInfo { hasNextPage endCursor } }"
_CONNECTION = "page: %s(first: 100, after: $cursor%s)" + _PAGE
_REPOSITORY = (
    "query($owner: String!, $name: String!, %s) {"
    " repository(owner: $owner, name: $name) { %s } }"
)
_QUALIFIED_ISSUE = _REPOSITORY % (
    "$number: Int!",
    f"issue(number: $number) {{ {_ISSUE_FIELDS} }}",
)
_NODE = "query($id: ID!%s) { node(id: $id) { ... on Issue { %s } } }"
_FIELD_TYPES = {
    "Text": "text: value",
    "Number": "number: value",
    "Date": "date: value",
    "SingleSelect": "selected: name",
    "MultiSelect": "multi: value",
}
_FIELD_NAMES = " ".join(f"... on IssueField{kind} {{ name }}" for kind in _FIELD_TYPES)
_FIELD_VALUES = " ".join(
    f"... on IssueField{kind}Value {{ {value} field {{ {_FIELD_NAMES} }} }}"
    for kind, value in _FIELD_TYPES.items()
)
_FIELD_KEYS = ("text", "number", "date", "selected", "multi")
_ENDPOINT = "number repository { nameWithOwner }"
_RELATIONS = ("subIssues", "blockedBy", "blocking", "relatesTo")
_NOTES = "id body updatedAt"
_PULL_REQUESTS = ", includeClosedPrs: true"
_TRANSITIONS = (
    "__typename ... on ClosedEvent { createdAt } ... on ReopenedEvent { createdAt }"
)
_TRANSITION_TYPES = ", itemTypes: [CLOSED_EVENT, REOPENED_EVENT]"


def at(value: object, *path: str) -> object:
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def endpoint_address(value: Mapping[str, object]) -> str:
    repo = at(value, "repository", "nameWithOwner")
    number = value.get("number")
    return f"{repo}#{number}" if repo and type(number) is int else "restricted"


def inventory_query(sections: Collection[str], filters: Collection[str]) -> str:
    """Include each requested connection's first page in the repository query."""
    nested = [("issueFieldValues", _FIELD_VALUES, ""), ("labels", "name", "")]
    if ({"notes", "runs"} & set(sections)) or ({"run", "pr"} & set(filters)):
        nested.append(("comments", _NOTES, ""))
    if "relations" in sections:
        nested.extend((field, _ENDPOINT, "") for field in _RELATIONS)
        nested.append(("timelineItems", _TRANSITIONS, _TRANSITION_TYPES))
    if "pr" in filters:
        nested.append(("closedByPullRequestsReferences", _ENDPOINT, _PULL_REQUESTS))
    shape = " ".join(
        [
            _ISSUE_FIELDS,
            *(f"{field}(first: 10{opts})" + _PAGE % fmt for field, fmt, opts in nested),
        ]
    )
    if "relations" in sections:
        shape += f" parent {{ {_ENDPOINT} }}"
    return _REPOSITORY % (
        "$cursor: String",
        "page: issues(first: 50, after: $cursor, states: [OPEN, CLOSED])"
        + _PAGE % shape,
    )
