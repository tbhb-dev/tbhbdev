"""GraphQL page reads and row hydration for issue snapshots."""

import time
from subprocess import CalledProcessError, SubprocessError  # nosec B404
from typing import TYPE_CHECKING, NoReturn, cast

from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.content.issue_client import Client
    from tbhbdev.content_model import Json

_F_VALS = """... on IssueFieldTextValue { text: value field {
... on IssueFieldText { name } } } ... on IssueFieldNumberValue { number: value
field { ... on IssueFieldNumber { name } } } ... on IssueFieldDateValue {
date: value field { ... on IssueFieldDate { name } } }
... on IssueFieldSingleSelectValue { selected: name field {
... on IssueFieldSingleSelect { name } } } ... on IssueFieldMultiSelectValue {
multi: value field { ... on IssueFieldMultiSelect { name } } }"""
_LINK = "number repository { nameWithOwner }"
_NESTED = {
    "issueFieldValues": _F_VALS,
    "labels": "name",
    "comments": "id body updatedAt",
    "subIssues": _LINK,
    "blockedBy": _LINK,
}
_W_FIELDS = """... on ProjectV2ItemFieldSingleSelectValue { name field {
... on ProjectV2SingleSelectField { name } } }
... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2Field { name } } }
... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2Field { name } } }
... on ProjectV2ItemFieldDateValue { date field { ... on ProjectV2Field { name } } }"""
_ISSUE_NODE = f"""id number title body state issueType {{ name }} updatedAt
parent {{ {_LINK} }}
issueFieldValues(first: 100) {{ nodes {{ {_F_VALS} }} pageInfo {{
hasNextPage endCursor }} }} labels(first: 100) {{ nodes {{ name }} pageInfo {{
hasNextPage endCursor }} }} comments(first: 100) {{ nodes {{ id body updatedAt }}
pageInfo {{ hasNextPage endCursor }} }}
subIssues(first: 100) {{ nodes {{ {_LINK} }} pageInfo {{ hasNextPage endCursor }} }}
blockedBy(first: 100) {{ nodes {{ {_LINK} }} pageInfo {{ hasNextPage endCursor }} }}"""
_REPO_QUERY = f"""query($owner: String!, $name: String!, $cursor: String) {{
repository(owner: $owner, name: $name) {{
nameWithOwner visibility isArchived defaultBranchRef {{ name }} updatedAt
issues(first: 100, after: $cursor, states: [OPEN, CLOSED]) {{
nodes {{ {_ISSUE_NODE} }} pageInfo {{ hasNextPage endCursor }} }} }} }}"""
_ISSUE_QUERY = f"""query($owner: String!, $name: String!, $number: Int!) {{
repository(owner: $owner, name: $name) {{ issue(number: $number) {{
{_ISSUE_NODE} }} }} }}"""
_ITEM_NODE = f"""id updatedAt
content {{ ... on Issue {{ number repository {{ nameWithOwner }} }} }}
fieldValues(first: 100) {{ nodes {{ {_W_FIELDS} }} pageInfo {{
hasNextPage endCursor }} }}"""
_WORK_QUERY = f"""query($project: ID!, $cursor: String) {{ node(id: $project) {{
... on ProjectV2 {{ id title items(first: 100, after: $cursor) {{
nodes {{ {_ITEM_NODE} }} pageInfo {{ hasNextPage endCursor }} }} }} }} }}"""
_ITEM_QUERY = f"""query($item: ID!) {{ node(id: $item) {{
... on ProjectV2Item {{ project {{ id }} {_ITEM_NODE} }} }} }}"""
_THROTTLED = "incomplete data, GitHub throttled the refresh"
_THROTTLE_REFUSALS = {
    "refused by the agent gh budget": "incomplete data, GitHub budget exhausted",
    "rate limit exceeded": "incomplete data, GitHub rate limit exhausted",
    "http 429": _THROTTLED,
}


def _refuse(message: str) -> NoReturn:
    raise Refused(message)


def _throttle_refusal(exc: CalledProcessError) -> str | None:
    reason = str(exc.stderr).casefold()
    return next(
        (msg for signal, msg in _THROTTLE_REFUSALS.items() if signal in reason), None
    )


def _graphql(api: Client, query: str, variables: Json, context: str) -> Json:
    delays = iter((1, 2))
    while True:
        try:
            resp = api.graphql(query, variables)
            break
        except CalledProcessError as exc:
            throttle = _throttle_refusal(exc)
            delay = next(delays, None)
            if delay is None or throttle != _THROTTLED:
                _refuse(f"{context}: {throttle or exc}")
            # Each attempt goes through gh and its budget reservation.
            time.sleep(delay)
        except (OSError, RuntimeError, ValueError, SubprocessError) as exc:
            _refuse(f"{context}: {exc}")
    if not isinstance(resp, dict) or resp.get("errors"):
        _refuse(f"{context}: GraphQL error")
    data = resp.get("data")
    if not isinstance(data, dict):
        _refuse(f"{context}: missing data")
    return data


def _page_info(conn: object, context: str) -> tuple[list[Json], bool, str | None]:
    if not isinstance(conn, dict):
        _refuse(f"{context}: missing connection")
    nodes, info = conn.get("nodes"), conn.get("pageInfo")
    if not isinstance(nodes, list) or not isinstance(info, dict):
        _refuse(f"{context}: invalid page")
    has_next, cursor = info.get("hasNextPage"), info.get("endCursor")
    if not isinstance(has_next, bool) or (has_next and not isinstance(cursor, str)):
        _refuse(f"{context}: invalid pageInfo")
    if not all(isinstance(n, dict) for n in cast("list[object]", nodes)):
        _refuse(f"{context}: restricted node in page")
    return cast("list[Json]", nodes), has_next, cast("str | None", cursor)


def _paginate(
    page_fn: Callable[[str | None], object], context: str, initial: object = None
) -> list[Json]:
    nodes, seen, cursor, has_next = cast("list[Json]", []), set[str](), None, True
    if initial is not None:
        nodes, has_next, cursor = _page_info(initial, context)
    while has_next:
        if initial is not None or cursor is not None:
            if cursor in seen:
                _refuse(f"{context}: missing or repeated cursor")
            seen.add(cast("str", cursor))
        batch, has_next, cursor = _page_info(page_fn(cursor), context)
        nodes.extend(batch)
        initial = True
    return nodes


def _extract_fields(nodes: list[Json]) -> Json:
    out: Json = {}
    keys = ("text", "number", "date", "selected", "multi", "name")
    for entry in nodes:
        meta = entry.get("field")
        name = meta.get("name") if isinstance(meta, dict) else None
        val = next((entry[k] for k in keys if k in entry), None)
        if isinstance(name, str) and val is not None:
            out[name] = val
    return out


def _link_address(node: object) -> str:
    repo = node.get("repository") if isinstance(node, dict) else None
    name = repo.get("nameWithOwner") if isinstance(repo, dict) else None
    number = node.get("number") if isinstance(node, dict) else None
    if isinstance(name, str) and type(number) is int:
        return f"{name.casefold()}#{number}"
    _refuse("restricted relation endpoint")


def _graph(node: Json, nested: dict[str, list[Json]]) -> Json:
    parent = node.get("parent")
    return {
        "parent": _link_address(parent) if parent is not None else None,
        "sub_issues": sorted(map(_link_address, nested["subIssues"])),
        "blocked_by": sorted(map(_link_address, nested["blockedBy"])),
    }


def _issue_row(api: Client, repo: str, node: Json) -> Json:
    number, node_id = node.get("number"), node.get("id")
    if type(number) is not int or not isinstance(node_id, str):
        _refuse(f"repository {repo}: invalid issue node")
    addr = f"{repo}#{number}"
    nested: dict[str, list[Json]] = {}
    for fname, sel in _NESTED.items():
        ctx = f"{addr} nested page {fname}"
        q = (
            f"query($id: ID!, $cursor: String) {{ node(id: $id) {{ ... on Issue {{ "
            f"{fname}(first: 100, after: $cursor) {{ nodes {{ {sel} }} "
            "pageInfo { hasNextPage endCursor } } } } }"
        )

        def _fetch(
            c: str | None, q: str = q, fn: str = fname, ctx: str = ctx
        ) -> object:
            it = _graphql(api, q, {"id": node_id, "cursor": c}, ctx).get("node")
            return it.get(fn) if isinstance(it, dict) else None

        nested[fname] = _paginate(_fetch, ctx, initial=node.get(fname))
    lbls = nested["labels"]
    issue_type = node.get("issueType")
    type_name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return {
        "address": addr,
        "repo": repo,
        "number": number,
        "node_id": node_id,
        "title": str(node.get("title", "")),
        "state": str(node.get("state", "")).lower(),
        "type": type_name if isinstance(type_name, str) else None,
        "body": str(node.get("body", "")),
        "fields": _extract_fields(nested["issueFieldValues"]),
        "labels": [r["name"] for r in lbls if isinstance(r.get("name"), str)],
        "comments": nested["comments"],
        "graph": _graph(node, nested),
        "updated_at": node.get("updatedAt"),
    }


def _work_item_row(node: Json, project: str) -> Json:
    item_id = node.get("id")
    if not isinstance(item_id, str):
        _refuse(f"Work project {project}: invalid item node")
    fnodes, has_next, _ = _page_info(node.get("fieldValues"), f"Work item {item_id}")
    if has_next:
        _refuse(f"Work item {item_id}: nested fieldValues unsupported")
    c = node.get("content")
    rm = c.get("repository") if isinstance(c, dict) else None
    rn = rm.get("nameWithOwner") if isinstance(rm, dict) else None
    num = c.get("number") if isinstance(c, dict) else None
    fields = _extract_fields(fnodes)
    status = fields.get("Status")
    addr = (
        f"{rn.casefold()}#{num}" if isinstance(rn, str) and type(num) is int else None
    )
    return {
        "item_id": item_id,
        "issue_address": addr,
        "status": status if isinstance(status, str) else None,
        "fields": fields,
        "updated_at": node.get("updatedAt"),
    }


def page_repo(api: Client, repo: str) -> tuple[Json, dict[str, Json]]:
    """Page repository metadata and hydrated issue rows for REPO."""
    owner, name = repo.split("/", 1)
    repo_state: Json | None = None

    def page_fn(cursor: str | None) -> object:
        nonlocal repo_state
        v: Json = {"owner": owner, "name": name, "cursor": cursor}
        r = _graphql(api, _REPO_QUERY, v, repo).get("repository")
        if not isinstance(r, dict):
            _refuse(f"repository {repo}: restricted or unavailable")
        if repo_state is None:
            br = r.get("defaultBranchRef")
            repo_state = {
                "repo": repo,
                "visibility": r.get("visibility"),
                "is_archived": r.get("isArchived") is True,
                "default_branch": br.get("name") if isinstance(br, dict) else None,
                "updated_at": r.get("updatedAt"),
            }
        return r.get("issues")

    rows = [_issue_row(api, repo, n) for n in _paginate(page_fn, repo)]
    return cast("Json", repo_state), {cast("str", r["address"]): r for r in rows}


def page_work_items(api: Client, work_project: str) -> dict[str, Json]:
    """Page Work project item rows for WORK_PROJECT."""

    def page_fn(cursor: str | None) -> object:
        v: Json = {"project": work_project, "cursor": cursor}
        p = _graphql(api, _WORK_QUERY, v, work_project).get("node")
        if not isinstance(p, dict):
            _refuse(f"Work project {work_project}: restricted or unavailable")
        return p.get("items")

    rows = [_work_item_row(n, work_project) for n in _paginate(page_fn, work_project)]
    return {cast("str", r["item_id"]): r for r in rows}


def fetch_issue(api: Client, address: str) -> Json | None:
    """Fetch the current row for ADDRESS, or None when the issue is gone."""
    repo, _, number = address.casefold().rpartition("#")
    owner, _, name = repo.partition("/")
    if not (owner and name and number.isdigit()):
        _refuse(f"invalid issue address {address}")
    v: Json = {"owner": owner, "name": name, "number": int(number)}
    repository = _graphql(api, _ISSUE_QUERY, v, address).get("repository")
    if not isinstance(repository, dict):
        _refuse(f"repository {repo}: restricted or unavailable")
    node = repository.get("issue")
    return _issue_row(api, repo, node) if isinstance(node, dict) else None


def fetch_work_item(api: Client, item_id: str, work_project: str | None) -> Json | None:
    """Fetch the current row for Work item ITEM_ID, or None when it is gone."""
    node = _graphql(api, _ITEM_QUERY, {"item": item_id}, item_id).get("node")
    if not isinstance(node, dict) or not node:
        return None
    project = node.get("project")
    if not isinstance(project, dict):
        _refuse(f"Work item {item_id}: project unavailable")
    return _work_item_row(node, item_id) if project.get("id") == work_project else None
