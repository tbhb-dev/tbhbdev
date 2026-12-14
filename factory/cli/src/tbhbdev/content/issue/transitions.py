"""Journaled issue status moves and reopens with workflow-gate validation."""

from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn, cast
from uuid import uuid4

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue import work_notes as issue_work_notes
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

OPEN_WORK_STATUSES = ("Backlog", "Todo", "In progress", "In review")
_ORG_WORK_FIELDS_QUERY = (
    "query($owner: String!) { organization(login: $owner) { issueFields(first: 50) "
    "{ nodes { ... on IssueFieldSingleSelect "
    "{ id name dataType options { id name } } } } } }"
)
_ISSUE_FIELD_VALUES_QUERY = (
    "query($owner: String!, $repo: String!, $number: Int!) { repository(owner: $owner, "
    "name: $repo) { issue(number: $number) { issueFieldValues(first: 50) { nodes { "
    "... on IssueFieldSingleSelectValue { selected: name field { ... on "
    "IssueFieldSingleSelect { name } } } } } } } }"
)
_SET_ORG_FIELDS_MUTATION = (
    "mutation($issue: ID!, $fields: [IssueFieldCreateOrUpdateInput!]!) { "
    "setIssueFieldValue(input: {issueId: $issue, issueFields: $fields}) "
    "{ issue { id } } }"
)
_WORK_ITEM_QUERY = """query($issue: ID!, $cursor: String) {
  node(id: $issue) { ... on Issue {
    projectItems(first: 100, after: $cursor, includeArchived: true) {
      nodes {
        id
        project {
          id title owner { ... on Organization { login } }
          field(name: "Status") { ... on ProjectV2SingleSelectField {
            id options { id name }
          } }
        }
        fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue {
          name
        } }
      }
      pageInfo { hasNextPage endCursor }
    }
  } }
}"""


@dataclass(frozen=True)
class TransitionContext:
    """Actor, request, client, and dry-run options for a journaled transition."""

    actor: str = ""
    request: tuple[str | None, int | None] = (None, None)
    client: Client | None = None
    caller: str = "tbhbdev"
    dry_run: bool = False


@dataclass(frozen=True)
class _StatusWrite:
    org: Json
    project: Json
    current_org: str | None
    current_project: object


def _refuse(msg: str) -> NoReturn:
    raise Refused(msg)


def _graphql_nodes(response: Json, *path: str) -> list[Json]:
    node: object = response.get("data")
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return cast("list[Json]", node) if isinstance(node, list) else []


def _read_field_values(api: Client, ref: IssueRef) -> dict[str, str]:
    resp = api.graphql(
        _ISSUE_FIELD_VALUES_QUERY,
        {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
    )
    nodes = _graphql_nodes(resp, "repository", "issue", "issueFieldValues", "nodes")
    return {
        name: selected
        for node in nodes
        if isinstance(field := node.get("field"), dict)
        and isinstance(name := field.get("name"), str)
        and isinstance(selected := node.get("selected"), str)
    }


def _check_entry_gates(values: dict[str, str], issue: Json, status: str) -> None:
    if values.get("Readiness") != "Ready":
        _refuse(f"Readiness must be Ready to move to {status}")
    issue_type = issue.get("type")
    type_name = issue_type.get("name") if isinstance(issue_type, dict) else None
    if type_name == "Defect" and values.get("Verification") != "Verified":
        _refuse(f"Verification must be Verified to move a Defect to {status}")


def _is_work_project(project: Json, owner: str) -> bool:
    login = cast("Json", project["owner"]).get("login")
    return (
        project["title"] == "Work"
        and isinstance(login, str)
        and login.casefold() == owner.casefold()
    )


def _work_item(api: Client, ref: IssueRef, issue_id: object) -> Json:
    cursor: object = None
    while True:
        response = api.graphql(_WORK_ITEM_QUERY, {"issue": issue_id, "cursor": cursor})
        data = cast("Json", response.get("data") or {})
        node = cast("Json", data.get("node") or {})
        items = cast("Json", node.get("projectItems") or {})
        for item in cast("list[Json | None]", items.get("nodes") or []):
            if item is not None and _is_work_project(
                cast("Json", item["project"]), ref.owner
            ):
                return item
        page = cast("Json", items.get("pageInfo") or {})
        cursor = page.get("endCursor")
        if not (page.get("hasNextPage") and cursor):
            _refuse(f"issue {ref.issue_id} is not on its organization's Work project")


def _status_option(field: Json, name: str, status: str) -> object:
    options = cast("list[Json]", field.get("options") or [])
    opt = next((o for o in options if o.get("name") == status), None)
    if opt is None:
        _refuse(f"{name} has no option {status!r}")
    return opt["id"]


def _project_value(item: Json) -> object:
    return cast("Json", item.get("fieldValueByName") or {}).get("name")


def _validate_work_status(
    api: Client, ref: IssueRef, issue: Json, status: str
) -> _StatusWrite:
    if status not in OPEN_WORK_STATUSES:
        _refuse(f"invalid Work status: {status!r}")
    resp = api.graphql(_ORG_WORK_FIELDS_QUERY, {"owner": ref.owner})
    nodes = _graphql_nodes(resp, "organization", "issueFields", "nodes")
    field = next((n for n in nodes if n.get("name") == "Work status"), None)
    if field is None:
        _refuse(f"organization {ref.owner} has no Work status field")
    option = _status_option(field, "Work status", status)
    values = _read_field_values(api, ref)
    if status != "Backlog":
        _check_entry_gates(values, issue, status)
    item = _work_item(api, ref, issue["node_id"])
    project = cast("Json", item["project"])
    project_field = cast("Json", project.get("field") or {})
    project_option = _status_option(project_field, "Work project Status", status)
    return _StatusWrite(
        org={
            "issue": issue["node_id"],
            "fields": [{"fieldId": field["id"], "singleSelectOptionId": option}],
        },
        project={
            "project": project["id"],
            "item": item["id"],
            "field": project_field["id"],
            "value": {"singleSelectOptionId": project_option},
        },
        current_org=values.get("Work status"),
        current_project=_project_value(item),
    )


def _apply_work_status(
    api: Client, ref: IssueRef, plan: _StatusWrite, status: str, caller: str
) -> None:
    if plan.current_org != status:
        api.graphql(_SET_ORG_FIELDS_MUTATION, plan.org)
        _audit(ref, "set_work_status", caller=caller)
    if plan.current_project != status:
        api.graphql(issue_journal.SET_FIELD, plan.project)
        _audit(ref, "set_project_field", caller=caller)
    if _read_field_values(api, ref).get("Work status") != status:
        msg = "GitHub issue read-back failed for Work status"
        raise RuntimeError(msg)
    if _project_value(_work_item(api, ref, plan.org["issue"])) != status:
        msg = "GitHub issue read-back failed for Work project Status"
        raise RuntimeError(msg)


def _check_note(api: Client, ref: IssueRef, text: str, check_text: CheckText) -> None:
    repo = f"{ref.owner}/{ref.repo}"
    check_text(api, text, "issue comment", _visibility(api, repo), repo=repo)


def _post_note(
    target: tuple[Client, IssueRef, CheckText],
    body: str,
    marker_state: tuple[str, bool],
    caller: str,
) -> int:
    api, ref, check_text = target
    marker, existing = marker_state
    marked = f"{body}\n\n<!-- tbhbdev-note:{marker} -->"
    _check_note(api, ref, marked, check_text)
    if (
        existing
        and (found := issue_work_notes.find_comment_by_marker(api, ref, marked))
        is not None
    ):
        return cast("int", found["id"])
    created = api.rest("POST", f"{ref.path}/comments", {"body": marked})
    _audit(ref, "add_comment", "pass", caller=caller)
    num = created.get("id")
    return num if isinstance(num, int) else 0


def _format_note(lines: Sequence[str], actor: str) -> str:
    body = "\n".join(line for line in lines if line)
    return f"{body}\n\n{actor}" if actor else body


def _validate_transition(
    target: tuple[Client, IssueRef, CheckText],
    issue: Json,
    state: tuple[str, bool, str],
    pending: Sequence[str],
    *,
    existing: bool,
) -> _StatusWrite | None:
    api, ref, check_text = target
    status, reopen, note = state
    if reopen and not existing and issue.get("state") == "open":
        _refuse(f"issue {ref.issue_id} is already open")
    plan = None
    if "set_work_status" in pending:
        if not reopen and issue.get("state") == "closed":
            _refuse(f"cannot move closed issue {ref.issue_id}; reopen it first")
        plan = _validate_work_status(api, ref, issue, status)
    _check_note(api, ref, note, check_text)
    return plan


def _execute_step(
    step: str,
    target: tuple[Client, IssueRef, CheckText],
    issue_and_plan: tuple[Json, _StatusWrite | None],
    opts: TransitionContext,
    info: tuple[str, str | None, bool, str, str, bool],
) -> Mapping[str, str | int]:
    api, ref, _ = target
    issue, plan = issue_and_plan
    status, reason, reopen, note, marker, existing = info
    if step == "add_comment":
        cid = _post_note(target, note, (marker, existing), opts.caller)
        return {"comment_id": cid}
    if step == "reopen_issue":
        if issue.get("state") != "open":
            api.rest("PATCH", ref.path, {"state": "open", "state_reason": "reopened"})
            if api.rest("GET", ref.path).get("state") != "open":
                msg = "GitHub issue read-back failed for reopened state"
                raise RuntimeError(msg)
            _audit(ref, "reopen_issue", caller=opts.caller)
        return {"state": "open"}
    _apply_work_status(api, ref, cast("_StatusWrite", plan), status, opts.caller)
    return (
        {"work_status": status}
        if reopen
        else {"work_status": status, "reason": reason or ""}
    )


def _run_journaled(
    target: tuple[Client, IssueRef, CheckText],
    opts: TransitionContext,
    info: tuple[str, str | None, bool, str, tuple[str, ...]],
) -> None:
    api, ref, _ = target
    status, reason, reopen, note, steps = info
    operation = "reopen_issue" if reopen else "move_issue"
    inputs: Json = {"status": status, "reason": reason, "actor": opts.actor}
    req_id, rev = opts.request
    scope = (
        issue_journal.IssueJournal().request(req_id, expected_revision=rev)
        if issue_journal.current_request.get() is None and req_id is not None
        else nullcontext()
    )
    with scope:
        cur = issue_journal.current_request.get()
        existing = False
        issue: Json = {}
        plan = None

        def check(pending: Sequence[str]) -> None:
            nonlocal existing, issue, plan
            existing = (
                cur is not None and cur.journal.receipt(cur.request_id) is not None
            )
            issue = api.rest("GET", ref.path)
            plan = _validate_transition(
                target, issue, (status, reopen, note), pending, existing=existing
            )

        with issue_journal.write_request((ref,), operation, inputs, steps, check) as st:
            journal, receipt = st or (None, None)
            pending = receipt.pending_steps if receipt is not None else steps
            marker = receipt.opaque_marker if receipt is not None else uuid4().hex
            step_info = (status, reason, reopen, note, marker, existing)
            for step in pending:
                data = _execute_step(step, target, (issue, plan), opts, step_info)
                if journal is not None and receipt is not None:
                    receipt = journal.advance(receipt, step, ref.issue_id, data=data)


def _transition(
    ref: IssueRef,
    ops: tuple[Client, CheckText],
    opts: TransitionContext,
    params: tuple[str, str | None, bool],
) -> Json:
    status, reason, reopen = params
    api, check_text = ops
    lines = (
        (
            "Reopened issue.",
            f"Work status: {status}",
            f"Reason: {reason}" if reason else "",
        )
        if reopen
        else (f"Work status: {status}", f"Reason: {reason}")
    )
    note = _format_note(lines, opts.actor)
    steps: tuple[str, ...] = (
        ("reopen_issue", "set_work_status", "add_comment")
        if reopen
        else ("set_work_status", "add_comment")
    )
    target = (api, ref, check_text)

    res: Json = {
        "issue": ref.issue_id,
        "work_status": status,
        **({"state": "open"} if reopen else {}),
    }
    if opts.dry_run:
        issue = api.rest("GET", ref.path)
        _validate_transition(
            target, issue, (status, reopen, note), steps, existing=False
        )
        return {"dry_run": True, **res}
    _run_journaled(target, opts, (status, reason, reopen, note, steps))
    return {"dry_run": False, **res}


def move_issue(
    ref: IssueRef,
    status: str,
    reason: str,
    ops: tuple[Client, CheckText],
    *,
    ctx: TransitionContext | None = None,
) -> Json:
    """Move an open issue to a new Work status with a reason and one note."""
    return _transition(ref, ops, ctx or TransitionContext(), (status, reason, False))


def reopen_issue(
    ref: IssueRef,
    ops: tuple[Client, CheckText],
    *,
    status: str = "Backlog",
    reason: str | None = None,
    ctx: TransitionContext | None = None,
) -> Json:
    """Reopen a closed issue, restore an open Work status, and append one note."""
    return _transition(ref, ops, ctx or TransitionContext(), (status, reason, True))
