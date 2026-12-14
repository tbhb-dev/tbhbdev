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
    from collections.abc import Callable, Mapping, Sequence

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


@dataclass(frozen=True)
class TransitionContext:
    """Actor, request, client, and dry-run options for a journaled transition."""

    actor: str = ""
    request: tuple[str | None, int | None] = (None, None)
    client: Client | None = None
    caller: str = "tbhbdev"
    dry_run: bool = False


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


def _check_entry_gates(api: Client, ref: IssueRef, issue: Json, status: str) -> None:
    values = _read_field_values(api, ref)
    if values.get("Readiness") != "Ready":
        _refuse(f"Readiness must be Ready to move to {status}")
    issue_type = issue.get("type")
    type_name = issue_type.get("name") if isinstance(issue_type, dict) else None
    if type_name == "Defect" and values.get("Verification") != "Verified":
        _refuse(f"Verification must be Verified to move a Defect to {status}")


def _validate_work_status(
    api: Client, ref: IssueRef, issue: Json, status: str
) -> tuple[str, str]:
    if status not in OPEN_WORK_STATUSES:
        _refuse(f"invalid Work status: {status!r}")
    resp = api.graphql(_ORG_WORK_FIELDS_QUERY, {"owner": ref.owner})
    nodes = _graphql_nodes(resp, "organization", "issueFields", "nodes")
    field = next((n for n in nodes if n.get("name") == "Work status"), None)
    if field is None:
        _refuse(f"organization {ref.owner} has no Work status field")
    options = cast("list[Json]", field.get("options") or [])
    opt = next((o for o in options if o.get("name") == status), None)
    if opt is None:
        _refuse(f"Work status has no option {status!r}")
    if status != "Backlog":
        _check_entry_gates(api, ref, issue, status)
    return cast("str", field["id"]), cast("str", opt["id"])


def _apply_work_status(
    api: Client, ref: IssueRef, issue: Json, status: str, caller: str
) -> None:
    fid, oid = _validate_work_status(api, ref, issue, status)
    entry: Json = {"fieldId": fid, "singleSelectOptionId": oid}
    api.graphql(
        _SET_ORG_FIELDS_MUTATION, {"issue": issue["node_id"], "fields": [entry]}
    )
    _audit(ref, "set_work_status", "not-needed", caller=caller)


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
) -> None:
    api, ref, check_text = target
    status, reopen, note = state
    if reopen and "reopen_issue" in pending and issue.get("state") == "open":
        _refuse(f"issue {ref.issue_id} is already open")
    if "set_work_status" in pending:
        if not reopen and issue.get("state") == "closed":
            _refuse(f"cannot move closed issue {ref.issue_id}; reopen it first")
        _validate_work_status(api, ref, issue, status)
    _check_note(api, ref, note, check_text)


def _execute_step(
    step: str,
    target: tuple[Client, IssueRef, CheckText],
    issue: Json,
    opts: TransitionContext,
    info: tuple[str, str | None, bool, str, str, bool],
) -> Mapping[str, str | int]:
    api, ref, _ = target
    status, reason, reopen, note, marker, existing = info
    if step == "add_comment":
        cid = _post_note(target, note, (marker, existing), opts.caller)
        return {"comment_id": cid}
    if step == "reopen_issue":
        api.rest("PATCH", ref.path, {"state": "open", "state_reason": "reopened"})
        _audit(ref, "reopen_issue", caller=opts.caller)
        return {"state": "open"}
    _apply_work_status(api, ref, issue, status, opts.caller)
    return (
        {"work_status": status}
        if reopen
        else {"work_status": status, "reason": reason or ""}
    )


def _run_journaled(
    target: tuple[Client, IssueRef, CheckText],
    issue: Json,
    opts: TransitionContext,
    info: tuple[str, str | None, bool, str, tuple[str, ...]],
    validate: Callable[[Sequence[str]], None],
) -> None:
    _, ref, _ = target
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

        def check(pending: Sequence[str]) -> None:
            nonlocal existing
            existing = (
                cur is not None and cur.journal.receipt(cur.request_id) is not None
            )
            validate(pending)

        with issue_journal.write_request((ref,), operation, inputs, steps, check) as st:
            journal, receipt = st or (None, None)
            pending = receipt.pending_steps if receipt is not None else steps
            marker = receipt.opaque_marker if receipt is not None else uuid4().hex
            step_info = (status, reason, reopen, note, marker, existing)
            for step in pending:
                data = _execute_step(step, target, issue, opts, step_info)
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
    issue = api.rest("GET", ref.path)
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

    def validate(pending: Sequence[str]) -> None:
        _validate_transition(target, issue, (status, reopen, note), pending)

    res: Json = {
        "issue": ref.issue_id,
        "work_status": status,
        **({"state": "open"} if reopen else {}),
    }
    if opts.dry_run:
        validate(steps)
        return {"dry_run": True, **res}
    _run_journaled(target, issue, opts, (status, reason, reopen, note, steps), validate)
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
