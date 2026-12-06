"""Journaled issue status moves and reopens with workflow-gate validation."""

from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn, Protocol, cast
from uuid import uuid4

from tbhbdev.content import issue_journal, issue_work_notes
from tbhbdev.content.issue_client import Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import Json, Refused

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


class _CheckText(Protocol):
    def __call__(
        self, api: Client, text: str, what: str, visibility: str, *, repo: str = ""
    ) -> None: ...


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


def _issue_type_name(issue: Json) -> str | None:
    issue_type = issue.get("type")
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return name if isinstance(name, str) else None


def _graphql_nodes(response: Json, *path: str) -> list[Json]:
    node: object = response.get("data")
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return cast("list[Json]", node) if isinstance(node, list) else []


def _find_work_status_field(api: Client, owner: str) -> Json | None:
    nodes = _graphql_nodes(
        api.graphql(_ORG_WORK_FIELDS_QUERY, {"owner": owner}),
        "organization",
        "issueFields",
        "nodes",
    )
    return next((n for n in nodes if n.get("name") == "Work status"), None)


def _read_issue_field_values(api: Client, ref: IssueRef) -> dict[str, str]:
    nodes = _graphql_nodes(
        api.graphql(
            _ISSUE_FIELD_VALUES_QUERY,
            {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
        ),
        "repository",
        "issue",
        "issueFieldValues",
        "nodes",
    )
    out: dict[str, str] = {}
    for node in nodes:
        field, selected = node.get("field"), node.get("selected")
        name = field.get("name") if isinstance(field, dict) else None
        if isinstance(name, str) and isinstance(selected, str):
            out[name] = selected
    return out


def _validate_work_status(
    api: Client, ref: IssueRef, issue: Json, status: str
) -> tuple[str, str]:
    if status not in OPEN_WORK_STATUSES:
        _refuse(f"invalid Work status: {status!r}")
    field = _find_work_status_field(api, ref.owner)
    if field is None:
        _refuse(f"organization {ref.owner} has no Work status field")
    options = cast("list[Json]", field.get("options") or [])
    option = next((opt for opt in options if opt.get("name") == status), None)
    if option is None:
        _refuse(f"Work status has no option {status!r}")
    if status in {"Todo", "In progress", "In review"}:
        values = _read_issue_field_values(api, ref)
        if values.get("Readiness") != "Ready":
            _refuse(f"Readiness must be Ready to move to {status}")
        if (
            _issue_type_name(issue) == "Defect"
            and values.get("Verification") != "Verified"
        ):
            _refuse(f"Verification must be Verified to move a Defect to {status}")
    return cast("str", field["id"]), cast("str", option["id"])


def _apply_work_status(
    api: Client, ref: IssueRef, issue: Json, status: str, *, caller: str
) -> None:
    field_id, option_id = _validate_work_status(api, ref, issue, status)
    entry: Json = {"fieldId": field_id, "singleSelectOptionId": option_id}
    api.graphql(
        _SET_ORG_FIELDS_MUTATION, {"issue": issue["node_id"], "fields": [entry]}
    )
    _audit(ref, "set_work_status", "not-needed", caller=caller)


def _post_transition_note(
    target: tuple[Client, IssueRef, _CheckText],
    note_body: str,
    marker_state: tuple[str, bool],
    *,
    caller: str,
) -> int:
    api, ref, check_text = target
    opaque_marker, existing_receipt = marker_state
    marked = f"{note_body}\n\n<!-- tbhbdev-note:{opaque_marker} -->"
    repo = f"{ref.owner}/{ref.repo}"
    check_text(api, marked, "issue comment", _visibility(api, repo), repo=repo)
    if (
        existing_receipt
        and (found := issue_work_notes.find_comment_by_marker(api, ref, marked))
        is not None
    ):
        return cast("int", found["id"])
    created = api.rest("POST", f"{ref.path}/comments", {"body": marked})
    _audit(ref, "add_comment", "pass", caller=caller)
    number = created.get("id")
    return number if isinstance(number, int) else 0


def _run_transition(
    target: tuple[Client, IssueRef, _CheckText],
    spec: tuple[str, Mapping[str, object], Sequence[str]],
    handlers: tuple[
        Callable[[Sequence[str]], None],
        Callable[[str], Mapping[str, str | int] | None],
        Callable[[], str],
    ],
    result: Json,
    ctx: TransitionContext,
) -> Json:
    api, ref, check_text = target
    operation, inputs, steps = spec
    validate, apply_step, build_note = handlers
    if ctx.dry_run:
        validate(steps)
        return {"dry_run": True, **result}
    request_id, expected_revision = ctx.request
    active = issue_journal.current_request.get()
    scope = (
        issue_journal.IssueJournal().request(
            request_id, expected_revision=expected_revision
        )
        if active is None and request_id is not None
        else nullcontext()
    )
    with scope:
        cur = issue_journal.current_request.get()
        existing = cur.journal.receipt(cur.request_id) is not None if cur else False
        with issue_journal.write_request(
            (ref,), operation, inputs, steps, validate
        ) as st:
            journal, receipt = st or (None, None)
            pending = receipt.pending_steps if receipt is not None else tuple(steps)
            marker = receipt.opaque_marker if receipt is not None else uuid4().hex
            for step in pending:
                if step == "add_comment":
                    cid = _post_transition_note(
                        (api, ref, check_text),
                        build_note(),
                        (marker, existing),
                        caller=ctx.caller,
                    )
                    data: Mapping[str, str | int] | None = {"comment_id": cid}
                else:
                    data = apply_step(step)
                if journal is not None and receipt is not None:
                    receipt = journal.advance(receipt, step, ref.issue_id, data=data)
    return {"dry_run": False, **result}


def _format_note(lines: Sequence[str], actor: str) -> str:
    body = "\n".join(line for line in lines if line)
    return f"{body}\n\n{actor}" if actor else body


def move_issue(
    ref: IssueRef,
    status: str,
    reason: str,
    ops: tuple[Client, _CheckText],
    *,
    ctx: TransitionContext | None = None,
) -> Json:
    """Move an open issue to a new Work status with a reason and one note."""
    opts = ctx or TransitionContext()
    api, check_text = ops
    issue = api.rest("GET", ref.path)
    note = _format_note((f"Work status: {status}", f"Reason: {reason}"), opts.actor)

    def validate(pending: Sequence[str]) -> None:
        if "set_work_status" in pending:
            if issue.get("state") == "closed":
                _refuse(f"cannot move closed issue {ref.issue_id}; reopen it first")
            _validate_work_status(api, ref, issue, status)
        repo = f"{ref.owner}/{ref.repo}"
        check_text(api, note, "issue comment", _visibility(api, repo), repo=repo)

    def apply_step(_step: str) -> Mapping[str, str | int]:
        _apply_work_status(api, ref, issue, status, caller=opts.caller)
        return {"work_status": status, "reason": reason}

    return _run_transition(
        (api, ref, check_text),
        (
            "move_issue",
            {"status": status, "reason": reason, "actor": opts.actor},
            ("set_work_status", "add_comment"),
        ),
        (validate, apply_step, lambda: note),
        {"issue": ref.issue_id, "work_status": status},
        opts,
    )


def reopen_issue(
    ref: IssueRef,
    ops: tuple[Client, _CheckText],
    *,
    status: str = "Backlog",
    reason: str | None = None,
    ctx: TransitionContext | None = None,
) -> Json:
    """Reopen a closed issue, restore an open Work status, and append one note."""
    opts = ctx or TransitionContext()
    api, check_text = ops
    issue = api.rest("GET", ref.path)
    note = _format_note(
        (
            "Reopened issue.",
            f"Work status: {status}",
            f"Reason: {reason}" if reason else "",
        ),
        opts.actor,
    )

    def validate(pending: Sequence[str]) -> None:
        if "reopen_issue" in pending and issue.get("state") == "open":
            _refuse(f"issue {ref.issue_id} is already open")
        if "set_work_status" in pending:
            _validate_work_status(api, ref, issue, status)
        repo = f"{ref.owner}/{ref.repo}"
        check_text(api, note, "issue comment", _visibility(api, repo), repo=repo)

    def apply_step(step: str) -> Mapping[str, str | int]:
        if step == "reopen_issue":
            api.rest("PATCH", ref.path, {"state": "open", "state_reason": "reopened"})
            _audit(ref, "reopen_issue", caller=opts.caller)
            return {"state": "open"}
        _apply_work_status(api, ref, issue, status, caller=opts.caller)
        return {"work_status": status}

    return _run_transition(
        (api, ref, check_text),
        (
            "reopen_issue",
            {"status": status, "reason": reason, "actor": opts.actor},
            ("reopen_issue", "set_work_status", "add_comment"),
        ),
        (validate, apply_step, lambda: note),
        {"issue": ref.issue_id, "state": "open", "work_status": status},
        opts,
    )
