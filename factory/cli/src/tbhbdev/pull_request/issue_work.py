# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Plan and verify Work project and organization ID writes for issue create."""

from typing import TYPE_CHECKING, cast

from tbhbdev.content import issues as content
from tbhbdev.content import org_fields

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import Client
    from tbhbdev.support.json import Json

_WORK_PROJECTS_QUERY = (
    "query($owner: String!) { organization(login: $owner) { "
    "projectsV2(first: 50) { nodes { id title fields(first: 50) "
    "{ nodes { ... on ProjectV2Field { id name dataType } ... on "
    "ProjectV2SingleSelectField { id name dataType options { id name } } } } } } } }"
)
_ISSUE_WORK_STATUS_QUERY = (
    "query($owner: String!, $repo: String!, $number: Int!) { "
    "repository(owner: $owner, name: $repo) { issue(number: $number) { "
    "projectItems(first: 20) { nodes { project { id } fieldValues(first: 50) { "
    "nodes { ... on ProjectV2ItemFieldSingleSelectValue { name "
    "field { ... on ProjectV2SingleSelectField { name } } } } } } } } } }"
)


def _nodes(root: object, *keys: str) -> list[Json]:
    cur: object = root
    for key in keys:
        cur = cur.get(key) if isinstance(cur, dict) else None
    return (
        [n for n in cast("list[object]", cur) if isinstance(n, dict)]
        if isinstance(cur, list)
        else []
    )


def plan_issue_writes(
    api: Client, repo: str, request_id: str, status: str
) -> tuple[str, dict[str, Json], dict[str, str | float]]:
    """Resolve the Work project, Status option, and org ID write."""
    owner = repo.split("/", 1)[0]
    org_nodes = _nodes(
        api.graphql(org_fields.ORG_FIELDS, {"owner": owner}),
        "data",
        "organization",
        "issueFields",
        "nodes",
    )
    if not any(n.get("name") == "ID" for n in org_nodes):
        msg = f"organization {owner} has no ID field"
        raise content.Refused(msg)
    projects = _nodes(
        api.graphql(_WORK_PROJECTS_QUERY, {"owner": owner}),
        "data",
        "organization",
        "projectsV2",
        "nodes",
    )
    work = next((p for p in projects if p.get("title") == "Work"), None)
    if work is None:
        msg = f"organization {owner} has no Work project"
        raise content.Refused(msg)
    work_id = cast("str", work["id"])
    status_spec = next(
        (f for f in _nodes(work, "fields", "nodes") if f.get("name") == "Status"), None
    )
    if status_spec is None:
        msg = f"Work project {work_id} has no Status field"
        raise content.Refused(msg)
    options = cast("list[Json]", status_spec.get("options") or [])
    opt = next((o for o in options if o.get("name") == status), None)
    if opt is None:
        msg = f"Work Status has no option {status!r}"
        raise content.Refused(msg)
    return (
        work_id,
        {cast("str", status_spec["id"]): {"singleSelectOptionId": opt["id"]}},
        {"ID": request_id},
    )


def verify_org_id_and_status(
    api: Client,
    ref: content.IssueRef,
    expected_id: str,
    work_project_id: str,
    expected_status: str,
) -> dict[str, bool]:
    """Read back org ID and Work Status and report whether each matches."""
    id_entry = org_fields.read_org_fields(ref, client=api).get("ID")
    id_ok = id_entry is not None and id_entry.readable and id_entry.value == expected_id
    resp = api.graphql(
        _ISSUE_WORK_STATUS_QUERY,
        {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
    )
    items = _nodes(resp, "data", "repository", "issue", "projectItems", "nodes")
    item = next(
        (
            it
            for it in items
            if isinstance(p := it.get("project"), dict)
            and p.get("id") == work_project_id
        ),
        None,
    )
    st = next(
        (
            fv.get("name")
            for fv in _nodes(item, "fieldValues", "nodes")
            if isinstance(f := fv.get("field"), dict) and f.get("name") == "Status"
        ),
        None,
    )
    return {"ID": id_ok, "Status": st == expected_status}
