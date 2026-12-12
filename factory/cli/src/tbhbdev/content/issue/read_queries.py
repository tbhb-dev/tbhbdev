# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""GraphQL selections for live issue reads."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

_ISSUE_FIELDS = "id number title body state issueType { name } updatedAt lastEditedAt"
CONNECTION = (
    "page: %s(first: 100, after: $cursor%s) {"
    " nodes { %s } totalCount pageInfo { hasNextPage endCursor } }"
)
REPOSITORY = (
    "query($owner: String!, $name: String!, %s) {"
    " repository(owner: $owner, name: $name) { %s } }"
)
QUALIFIED_ISSUE = REPOSITORY % (
    "$number: Int!",
    f"issue(number: $number) {{ {_ISSUE_FIELDS} }}",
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
COMMENT_FIELDS = "id body updatedAt"
TRANSITIONS = (
    "__typename ... on ClosedEvent { createdAt } ... on ReopenedEvent { createdAt }"
)
TRANSITION_TYPES = ", itemTypes: [CLOSED_EVENT, REOPENED_EVENT]"
CLOSED_PRS = ", includeClosedPrs: true"


def inventory_query(sections: Sequence[str], filters: Collection[str]) -> str:
    """Build a repository query with the requested first pages of issue details."""
    fields = {"issueFieldValues": FIELD_VALUES, "labels": "name"}
    options = {
        "timelineItems": TRANSITION_TYPES,
        "closedByPullRequestsReferences": CLOSED_PRS,
    }
    parent = ""
    if {"notes", "runs"}.intersection(sections) or {"run", "pr"}.intersection(filters):
        fields["comments"] = COMMENT_FIELDS
    if "relations" in sections:
        fields.update(dict.fromkeys(RELATIONS, ENDPOINT))
        parent = f"parent {{ {ENDPOINT} }}"
    if "pr" in filters:
        fields["closedByPullRequestsReferences"] = ENDPOINT
    if "transitions" in sections:
        fields["timelineItems"] = TRANSITIONS
    # Keep each repository page small enough to include the first nested pages.
    nested = " ".join(
        f"{field}(first: 10{options.get(field, '')}) {{ nodes {{ {shape} }}"
        " totalCount pageInfo { hasNextPage endCursor } }"
        for field, shape in fields.items()
    )
    return REPOSITORY % (
        "$cursor: String",
        CONNECTION
        % (
            "issues",
            ", states: [OPEN, CLOSED]",
            f"{_ISSUE_FIELDS} {parent} {nested}",
        ),
    )
