"""Scan and audit GitHub issue and project writes."""

import re
import subprocess  # nosec B404
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote
from uuid import uuid4

from tbhbdev.content import issue_create, issue_journal, issue_relationships
from tbhbdev.content.issue_client import Client, GhClient, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.content_vet import SCHEMAS, check, check_close, format_refusal
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request.tools import find_tool, root

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

type ProjectFields = Mapping[str, Json]

__all__ = [
    "ADD_ITEM",
    "CLOSE_STATE_REASONS",
    "OPEN_WORK_STATUSES",
    "SET_FIELD",
    "WORK_NOTE_KINDS",
    "Client",
    "GhClient",
    "IssueRef",
    "Json",
    "ProjectFields",
    "Refused",
    "WorkNote",
    "add_comment",
    "add_to_project",
    "close_issue",
    "create_issue",
    "link_dependency",
    "link_sub_issue",
    "move_issue",
    "reopen_issue",
    "transition_close_issue",
    "unlink_dependency",
    "unlink_sub_issue",
]

ADD_ITEM = issue_journal.ADD_ITEM
SET_FIELD = issue_journal.SET_FIELD
WORK_NOTE_KINDS = ("update", "evidence", "handoff", "blocker", "decision", "answer")
OPEN_WORK_STATUSES = ("Backlog", "Todo", "In progress", "In review")
CLOSE_STATE_REASONS = {
    "completed": "completed",
    "not-planned": "not_planned",
    "superseded": "not_planned",
    "duplicate": "duplicate",
}
_BUILD_ISSUE_TYPES = frozenset({"Task", "Defect", "Chore"})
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
_SHORT_REF = re.compile(
    r"(?:(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+))?#?(?P<number>[1-9][0-9]*)"
)

_WORK_NOTE = Path(__file__).resolve().parents[1] / "pm"

_VAULT_ONLY_REPO = "tbhb-dev/tbhbdev"
_PRIVATE_PATH = re.compile(
    r"(?<![\w.-])(?:(?:Decisions|Reports|Designs|Plans|Issues)[\\/]"
    r"|(?:\.bazel_env|\.local[\\/](?:bin|share[\\/](?:mise|tbhbdev)"
    r"|state[\\/](?:tbhbdev|tbhb)))(?![\w.-]))"
)
_REPO_REFERENCE = re.compile(
    r"(?<![\w./-])(?:https?://github\.com/)?(?P<repo>[a-z0-9-]+/[a-z0-9_.-]+)"
    r"(?:#[0-9]+\b|/(?:issues|pull|actions)(?![\w.-]))",
    re.IGNORECASE,
)
_FRONTMATTER = re.compile(
    r"\A(---\r?\n)(.*?)(?=^---[ \t]*(?:\r?\n|$))", re.MULTILINE | re.DOTALL
)
_ORIGIN = re.compile(
    r"""^(?:origin|"origin"|'origin'):[^\n]*(?:\n[ \t][^\n]*)*\n?""", re.MULTILINE
)


def _client(
    client: Client | None, repository: str, *, projects: bool = False
) -> Client:
    if client is not None:
        return client
    api = GhClient()
    if isinstance(GhClient, type) and isinstance(api, GhClient):
        api.configure(repository, projects=projects)
    return api


def _scan(text: str, what: str, visibility: str) -> None:
    try:
        secret_scan.scan(
            text,
            what,
            root=root(),
            gitleaks=find_tool("gitleaks", unwrapped=True),
            visibility=visibility,
        )
    except secret_scan.FindingRefusal as exc:
        raise Refused(str(exc)) from None
    except SystemExit, OSError, UnicodeError, subprocess.TimeoutExpired:
        message = f"cannot scan {what} for secrets"
        raise Refused(message) from None


def _outgoing_body(text: str) -> str:
    """Remove source-only frontmatter while keeping the remaining text as written."""
    return _FRONTMATTER.sub(lambda match: match[1] + _ORIGIN.sub("", match[2]), text)


def _check_text(
    api: Client, text: str, what: str, visibility: str, *, repo: str = ""
) -> None:
    _scan(text, what, visibility)
    decoded = unquote(unescape(text))
    if visibility != "PRIVATE" and _PRIVATE_PATH.search(decoded):
        message = (
            f"refusing {what}: private path. Keep the draft for a private destination."
        )
        raise Refused(message)
    references = {match["repo"] for match in _REPO_REFERENCE.finditer(decoded)}
    for reference in sorted(references - {repo}):
        with suppress(Refused, OSError, ValueError, subprocess.CalledProcessError):
            if _visibility(api, reference) == "PUBLIC":
                continue
        message = (
            f"refusing {what}: cannot confirm that a repository reference "
            "is public. Keep the draft for its private destination."
        )
        raise Refused(message)


def create_issue(  # noqa: PLR0913 -- Public plugin interface.
    repo: str,
    title: str,
    body: str,
    *,
    issue_type: str,
    labels: Sequence[str] = (),
    fields: ProjectFields | None = None,
    project: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> IssueRef | Json:
    if repo == _VAULT_ONLY_REPO:
        message = (
            f"{_VAULT_ONLY_REPO} uses the local vault as its issue tracker; "
            "create a local issue file instead of a GitHub issue"
        )
        raise Refused(message)
    api = _client(client, repo, projects=project is not None)
    visibility = _visibility(api, repo)
    body = _outgoing_body(body)
    labels = list(labels)
    for text, what in (
        (title, "issue title"),
        (body, "issue body"),
        (issue_type, "issue type"),
        *((label, "issue label") for label in labels),
    ):
        _check_text(api, text, what, visibility, repo=repo)
    if project is not None and fields:
        _check_project_fields(api, project, fields)
    payload: Json = {
        "title": title,
        "body": body,
        "type": issue_type,
        "labels": labels,
    }
    if dry_run:
        if project is not None:
            return {
                "issue": payload,
                "project": issue_journal.project_preview(
                    project, "<created-issue-node-id>", fields
                ),
            }
        return payload
    return issue_create.create_issue((api, repo, payload, caller), (project, fields))


@dataclass(frozen=True)
class WorkNote:
    """An append request and the attribution supplied for its source."""

    text: str
    kind: str | None
    corrects: int | None
    original: tuple[str | None, str | None]
    request: tuple[str, int | None]


def _work_note_body(api: Client, ref: IssueRef, note: WorkNote) -> str:
    template = (_WORK_NOTE / "templates/work-note.txt").read_text(encoding="utf-8")
    text = template.replace("{{note}}", note.text.strip()).strip()
    draft = normalize(text, object="issue-comment", variant="work-note", metadata={})
    schema = _WORK_NOTE / "schemas/issue-comment.work-note.cue"
    checked = check(draft, SCHEMAS, variant_schema=schema, definition="#Variant")
    if checked.refusals:
        message = "\n".join(map(format_refusal, checked.refusals))
        raise Refused(message)

    reply = api.graphql("query { viewer { login } }", {})
    viewers = cast("dict[str, Json]", reply.get("data") or {})
    login = viewers.get("viewer", {}).get("login")
    if not isinstance(login, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]+(?:\[bot\])?", login
    ):
        message = "cannot confirm the authenticated duty for the work note"
        raise Refused(message)

    kind = note.kind or "update"
    lines = [f"Work note kind: {kind}", f"Authenticated duty: `{login}`"]
    if note.corrects is not None:
        link = f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}"
        lines.append(
            f"Corrects: [comment {note.corrects}]({link}#issuecomment-{note.corrects})"
        )
    for label, value in zip(("author", "time"), note.original, strict=True):
        if value is not None:
            source = escape(" ".join(value.split()), quote=False)
            lines.append(f"Original {label}: <code>{source}</code>")
    return "\n".join(f"- {line}" for line in lines) + f"\n\n{text}"


def _find_comment_by_marker(
    api: Client, ref: IssueRef, marked_body: object
) -> Json | None:
    page_size = 100
    page = 1
    while True:
        path = f"{ref.path}/comments?per_page={page_size}&page={page}"
        response: object = api.rest("GET", path)
        if not isinstance(response, list):
            message = "work note recovery could not read issue comments"
            raise TypeError(message)
        for comment in cast("list[Json]", response):
            if comment.get("body") == marked_body:
                return comment
        if len(response) < page_size:
            return None
        page += 1


def _recover_work_note(api: Client, ref: IssueRef, marked_body: object) -> Json:
    if (found := _find_comment_by_marker(api, ref, marked_body)) is not None:
        return found
    message = "work note outcome is uncertain because its marker was not found"
    raise RuntimeError(message)


def add_comment(
    ref: IssueRef,
    text: str | WorkNote,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Scan and audit an issue comment, with a durable ID for a work note."""
    repo = f"{ref.owner}/{ref.repo}"
    api = _client(client, repo)
    if isinstance(text, str):
        return _write_text(ref, (api, caller), text, None, dry_run=dry_run)
    note = text
    body = _work_note_body(api, ref, note)

    def payload(opaque: str, *, check_correction: bool) -> Json:
        text = f"{body}\n\n<!-- tbhbdev-note:{opaque} -->"
        _check_text(api, text, "issue comment", _visibility(api, repo), repo=repo)
        if check_correction and note.corrects is not None:
            previous = api.rest("GET", f"/repos/{repo}/issues/comments/{note.corrects}")
            if previous.get("issue_url") != f"https://api.github.com{ref.path}":
                message = "the corrected comment must belong to this issue"
                raise Refused(message)
        return {"body": text}

    if dry_run:
        return payload(uuid4().hex, check_correction=True)

    step = "add_comment"
    digest = issue_journal.request_digest(step, {"issue": ref.issue_id, "body": body})
    journal = issue_journal.IssueJournal()
    request_id, revision = note.request
    with (
        journal.request(request_id, expected_revision=revision),
        journal.lock_ids([f"request:{request_id}", ref.issue_id]),
    ):
        existing = journal.receipt(request_id)
        with journal.reservation(digest, (step,), ref.issue_id) as receipt:
            if receipt.status == "completed":
                return {"id": receipt.data["comment_id"]}
            outgoing = payload(receipt.opaque_marker, check_correction=existing is None)
        if existing is None:
            result = api.rest("POST", f"{ref.path}/comments", outgoing)
        else:
            result = _recover_work_note(api, ref, outgoing["body"])
        number = result.get("id")
        if type(number) is not int or number <= 0:
            message = "work note outcome is uncertain: GitHub returned no comment ID"
            raise ValueError(message)
        _audit(ref, step, "pass", caller=caller)
        journal.advance(receipt, step, ref.issue_id, data={"comment_id": number})
        return {"id": number}


def close_issue(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    reason: str,
    *,
    comment: str | None = None,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    state_reason = {
        "completed": "completed",
        "not-planned": "not_planned",
        "duplicate": "duplicate",
    }[reason]
    api = _client(client, f"{ref.owner}/{ref.repo}")
    return _write_text(ref, (api, caller), comment, state_reason, dry_run=dry_run)


def _check_completed_close(api: Client, ref: IssueRef) -> None:
    body = api.rest("GET", ref.path).get("body") or ""
    draft = normalize(f"# Issue\n\n{body}", object="issue", variant="", metadata={})
    if refusals := check_close(draft):
        message = "\n".join(map(format_refusal, refusals))
        raise Refused(message)


def _write_text(
    ref: IssueRef,
    context: tuple[Client, str],
    comment: str | None,
    state_reason: str | None,
    *,
    dry_run: bool,
) -> Json | None:
    api, _ = context
    writes: dict[str, Json] = {}
    if comment is not None:
        comment = _outgoing_body(comment)
        writes["add_comment"] = {"body": comment}
    if state_reason is not None:
        writes["close_issue"] = {"state": "closed", "state_reason": state_reason}

    def validate(pending: Sequence[str]) -> None:
        # The initial close check covers both steps in a close receipt.
        if state_reason == "completed" and len(pending) == len(writes):
            _check_completed_close(api, ref)
        if comment is not None and "add_comment" in pending:
            repo = f"{ref.owner}/{ref.repo}"
            _check_text(
                api, comment, "issue comment", _visibility(api, repo), repo=repo
            )

    if dry_run:
        validate(tuple(writes))
        if comment is not None and state_reason is not None:
            return {"comment": writes["add_comment"], "issue": writes["close_issue"]}
        return next(iter(writes.values()))
    with issue_journal.write_request(
        (ref,), "write_text", writes, tuple(writes), validate
    ) as state:
        issue_journal.apply_text_writes(ref, writes, (*context, _audit), state)
    return None


def link_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    # Mutmut's wrapper binds this default before calling a mutant.
    caller: str = "tbhbdev",  # pragma: no mutate
    dry_run: bool = False,
) -> Json | None:
    """Delegate sub-issue linking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{parent.owner}/{parent.repo}")
    return issue_relationships.link_sub_issue(
        parent, child, client=api, caller=caller, dry_run=dry_run
    )


def unlink_sub_issue(
    parent: IssueRef,
    child: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate sub-issue unlinking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{parent.owner}/{parent.repo}")
    return issue_relationships.unlink_sub_issue(
        parent, child, client=api, caller=caller, dry_run=dry_run
    )


def link_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate dependency linking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{blocked.owner}/{blocked.repo}")
    return issue_relationships.link_dependency(
        blocked, blocker, client=api, caller=caller, dry_run=dry_run
    )


def unlink_dependency(
    blocked: IssueRef,
    blocker: IssueRef,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Delegate dependency unlinking to issue_relationships using issues.GhClient."""
    api = _client(client, f"{blocked.owner}/{blocked.repo}")
    return issue_relationships.unlink_dependency(
        blocked, blocker, client=api, caller=caller, dry_run=dry_run
    )


_PROJECT_VISIBILITY = """query($project: ID!) {
  node(id: $project) { ... on ProjectV2 { id public } }
}"""


def _check_project_fields(api: Client, project: str, fields: ProjectFields) -> None:
    response = api.graphql(_PROJECT_VISIBILITY, {"project": project})
    data = response.get("data")
    node = data.get("node") if isinstance(data, dict) else None
    record = node if isinstance(node, dict) else {}
    public = record.get("public")
    if record.get("id") != project or not isinstance(public, bool):
        message = "cannot confirm issue project visibility"
        raise Refused(message)
    visibility = "PUBLIC" if public else "PRIVATE"
    for field in fields.values():
        if isinstance(value := field.get("text"), str):
            _check_text(api, value, "issue project field", visibility)


def add_to_project(  # noqa: PLR0913 -- Public plugin interface.
    ref: IssueRef,
    project: str,
    fields: ProjectFields | None = None,
    *,
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json | None:
    """Accept a project node ID and field IDs mapped to GraphQL field values."""
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)

    def validate(_pending: Sequence[str]) -> None:
        if fields:
            _check_project_fields(api, project, fields)

    steps = issue_journal.project_steps(fields)
    if dry_run:
        validate(steps)
        issue = api.rest("GET", ref.path)
        return issue_journal.project_preview(project, issue["node_id"], fields)
    inputs: Json = {"project": project, "fields": dict(fields or {})}
    with issue_journal.write_request(
        (ref,), "add_to_project", inputs, steps, validate
    ) as state:
        issue_journal.write_project(ref, project, fields, (api, caller, _audit), state)
    return None


def _resolve_ref(raw: str, default_ref: IssueRef) -> IssueRef:
    match = _SHORT_REF.fullmatch(raw.strip())
    if match is None:
        message = f"invalid reference: {raw!r}"
        raise Refused(message)
    owner = match["owner"] or default_ref.owner
    repo = match["repo"] or default_ref.repo
    return IssueRef(owner, repo, int(match["number"]))


def _issue_type_name(issue: Json) -> str | None:
    issue_type = issue.get("type")
    if isinstance(issue_type, dict):
        name = issue_type.get("name")
        return name if isinstance(name, str) else None
    return None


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
    result: dict[str, str] = {}
    for node in nodes:
        field, selected = node.get("field"), node.get("selected")
        name = field.get("name") if isinstance(field, dict) else None
        if isinstance(name, str) and isinstance(selected, str):
            result[name] = selected
    return result


def _validate_work_status(
    api: Client, ref: IssueRef, issue: Json, status: str
) -> tuple[str, str]:
    if status not in OPEN_WORK_STATUSES:
        message = f"invalid Work status: {status!r}"
        raise Refused(message)
    field = _find_work_status_field(api, ref.owner)
    if field is None:
        message = f"organization {ref.owner} has no Work status field"
        raise Refused(message)
    options = cast("list[Json]", field.get("options") or [])
    option = next((opt for opt in options if opt.get("name") == status), None)
    if option is None:
        message = f"Work status has no option {status!r}"
        raise Refused(message)
    if status in {"Todo", "In progress", "In review"}:
        values = _read_issue_field_values(api, ref)
        if values.get("Readiness") != "Ready":
            message = f"Readiness must be Ready to move to {status}"
            raise Refused(message)
        if (
            _issue_type_name(issue) == "Defect"
            and values.get("Verification") != "Verified"
        ):
            message = f"Verification must be Verified to move a Defect to {status}"
            raise Refused(message)
    return cast("str", field["id"]), cast("str", option["id"])


def _apply_work_status(
    api: Client,
    ref: IssueRef,
    issue: Json,
    status: str | None,
    *,
    caller: str,
) -> None:
    if status is None:
        field = _find_work_status_field(api, ref.owner)
        if field is None:
            return
        entry: Json = {"fieldId": field["id"], "singleSelectOptionId": None}
        verb = "clear_work_status"
    else:
        field_id, option_id = _validate_work_status(api, ref, issue, status)
        entry = {"fieldId": field_id, "singleSelectOptionId": option_id}
        verb = "set_work_status"
    api.graphql(
        _SET_ORG_FIELDS_MUTATION,
        {"issue": issue["node_id"], "fields": [entry]},
    )
    _audit(ref, verb, "not-needed", caller=caller)


def _post_transition_note(
    target: tuple[Client, IssueRef],
    note_body: str,
    marker_state: tuple[str, bool],
    *,
    caller: str,
) -> int:
    api, ref = target
    opaque_marker, existing_receipt = marker_state
    marked_body = f"{note_body}\n\n<!-- tbhbdev-note:{opaque_marker} -->"
    repo = f"{ref.owner}/{ref.repo}"
    _check_text(api, marked_body, "issue comment", _visibility(api, repo), repo=repo)
    if (
        existing_receipt
        and (found := _find_comment_by_marker(api, ref, marked_body)) is not None
    ):
        return cast("int", found["id"])
    created = api.rest("POST", f"{ref.path}/comments", {"body": marked_body})
    _audit(ref, "add_comment", "pass", caller=caller)
    number = created.get("id")
    return number if isinstance(number, int) else 0


def _run_transition(  # noqa: PLR0913 -- Shared transition runner.
    target: tuple[Client, IssueRef],
    spec: tuple[str, Mapping[str, object], Sequence[str]],
    handlers: tuple[
        Callable[[Sequence[str]], None],
        Callable[[str], Mapping[str, str | int] | None],
        Callable[[], str],
    ],
    result: Json,
    *,
    request: tuple[str | None, int | None] = (None, None),
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    api, ref = target
    operation, inputs, steps = spec
    validate, apply_step, build_note = handlers
    if dry_run:
        validate(steps)
        return {"dry_run": True, **result}
    request_id, expected_revision = request
    active = issue_journal.current_request.get()
    scope = (
        issue_journal.IssueJournal().request(
            request_id, expected_revision=expected_revision
        )
        if active is None and request_id is not None
        else nullcontext()
    )
    with scope:
        current = issue_journal.current_request.get()
        existing = (
            current.journal.receipt(current.request_id) is not None
            if current is not None
            else False
        )
        with issue_journal.write_request(
            (ref,), operation, inputs, steps, validate
        ) as state:
            journal, receipt = state or (None, None)
            pending = receipt.pending_steps if receipt is not None else tuple(steps)
            marker = receipt.opaque_marker if receipt is not None else uuid4().hex
            for step in pending:
                if step == "add_comment":
                    comment_id = _post_transition_note(
                        (api, ref),
                        build_note(),
                        (marker, existing),
                        caller=caller,
                    )
                    data: Mapping[str, str | int] | None = {"comment_id": comment_id}
                else:
                    data = apply_step(step)
                if journal is not None and receipt is not None:
                    receipt = journal.advance(receipt, step, ref.issue_id, data=data)
    return {"dry_run": False, **result}


def _format_note(lines: Sequence[str], actor: str) -> str:
    body = "\n".join(line for line in lines if line)
    return f"{body}\n\n{actor}" if actor else body


def move_issue(  # noqa: PLR0913 -- Public transition interface.
    ref: IssueRef,
    status: str,
    reason: str,
    *,
    actor: str = "",
    request: tuple[str | None, int | None] = (None, None),
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    """Move an open issue to a new Work status with a reason and one note."""
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)
    issue = api.rest("GET", ref.path)
    note = _format_note((f"Work status: {status}", f"Reason: {reason}"), actor)

    def validate(pending: Sequence[str]) -> None:
        if "set_work_status" in pending:
            if issue.get("state") == "closed":
                message = f"cannot move closed issue {ref.issue_id}; reopen it first"
                raise Refused(message)
            _validate_work_status(api, ref, issue, status)
        if "add_comment" in pending:
            repo = f"{ref.owner}/{ref.repo}"
            _check_text(api, note, "issue comment", _visibility(api, repo), repo=repo)

    def apply_step(_step: str) -> Mapping[str, str | int]:
        _apply_work_status(api, ref, issue, status, caller=caller)
        return {"work_status": status, "reason": reason}

    return _run_transition(
        (api, ref),
        (
            "move_issue",
            {"status": status, "reason": reason, "actor": actor},
            ("set_work_status", "add_comment"),
        ),
        (validate, apply_step, lambda: note),
        {"issue": ref.issue_id, "work_status": status},
        request=request,
        caller=caller,
        dry_run=dry_run,
    )


def reopen_issue(  # noqa: PLR0913 -- Public transition interface.
    ref: IssueRef,
    *,
    status: str = "Backlog",
    reason: str | None = None,
    actor: str = "",
    request: tuple[str | None, int | None] = (None, None),
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    """Reopen a closed issue, restore an open Work status, and append one note."""
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)
    issue = api.rest("GET", ref.path)
    note = _format_note(
        (
            "Reopened issue.",
            f"Work status: {status}",
            f"Reason: {reason}" if reason else "",
        ),
        actor,
    )

    def validate(pending: Sequence[str]) -> None:
        if "reopen_issue" in pending and issue.get("state") == "open":
            message = f"issue {ref.issue_id} is already open"
            raise Refused(message)
        if "set_work_status" in pending:
            _validate_work_status(api, ref, issue, status)
        if "add_comment" in pending:
            repo = f"{ref.owner}/{ref.repo}"
            _check_text(api, note, "issue comment", _visibility(api, repo), repo=repo)

    def apply_step(step: str) -> Mapping[str, str | int]:
        if step == "reopen_issue":
            api.rest("PATCH", ref.path, {"state": "open", "state_reason": "reopened"})
            _audit(ref, "reopen_issue", caller=caller)
            return {"state": "open"}
        _apply_work_status(api, ref, issue, status, caller=caller)
        return {"work_status": status}

    return _run_transition(
        (api, ref),
        (
            "reopen_issue",
            {"status": status, "reason": reason, "actor": actor},
            ("reopen_issue", "set_work_status", "add_comment"),
        ),
        (validate, apply_step, lambda: note),
        {"issue": ref.issue_id, "state": "open", "work_status": status},
        request=request,
        caller=caller,
        dry_run=dry_run,
    )


def _verify_merge_evidence(
    api: Client, ref: IssueRef, merged_pr: str | None
) -> tuple[str, str]:
    if merged_pr is None:
        message = f"closing completed {ref.issue_id} requires verified merge evidence"
        raise Refused(message)
    pr_ref = _resolve_ref(merged_pr, ref)
    pr = api.rest("GET", f"/repos/{pr_ref.owner}/{pr_ref.repo}/pulls/{pr_ref.number}")
    merged = pr.get("merged") is True or (
        pr.get("merged") is None and bool(pr.get("merged_at"))
    )
    if not merged:
        message = (
            f"cannot close {ref.issue_id}: pull request {pr_ref.issue_id} is not merged"
        )
        raise Refused(message)
    merged_by = pr.get("merged_by")
    merger = merged_by.get("login") if isinstance(merged_by, dict) else None
    if not isinstance(merger, str) or not merger.strip():
        message = (
            f"cannot close {ref.issue_id}: pull request {pr_ref.issue_id} "
            "has no merged closer"
        )
        raise Refused(message)
    return pr_ref.issue_id, merger


def _verify_surviving_issue(
    api: Client, ref: IssueRef, duplicate_of: str | None
) -> str:
    if duplicate_of is None:
        message = "closing as duplicate requires the surviving issue"
        raise Refused(message)
    surviving = _resolve_ref(duplicate_of, ref)
    if surviving == ref:
        message = "surviving issue cannot be the issue being closed"
        raise Refused(message)
    target = api.rest("GET", surviving.path)
    if not isinstance(target, dict) or target.get("number") is None:
        message = f"surviving issue {surviving.issue_id} not found"
        raise Refused(message)
    return surviving.issue_id


def _validate_close_evidence(
    target: tuple[Client, IssueRef, Json],
    reason: str,
    merged_pr: str | None,
    duplicate_of: str | None,
    evidence: dict[str, str],
) -> None:
    api, ref, issue = target
    if issue.get("state") == "closed":
        message = f"issue {ref.issue_id} is already closed"
        raise Refused(message)
    if reason == "completed":
        body = str(issue.get("body") or "")
        draft = normalize(f"# Issue\n\n{body}", object="issue", variant="", metadata={})
        if refusals := check_close(draft):
            message = "\n".join(map(format_refusal, refusals))
            raise Refused(message)
        if _issue_type_name(issue) in _BUILD_ISSUE_TYPES or merged_pr is not None:
            evidence["pr"], evidence["merger"] = _verify_merge_evidence(
                api, ref, merged_pr
            )
    elif reason == "duplicate":
        evidence["surviving"] = _verify_surviving_issue(api, ref, duplicate_of)


def transition_close_issue(  # noqa: PLR0913 -- Public transition interface.
    ref: IssueRef,
    reason: str,
    *,
    comment: str | None = None,
    merged_pr: str | None = None,
    duplicate_of: str | None = None,
    actor: str = "",
    request: tuple[str | None, int | None] = (None, None),
    client: Client | None = None,
    caller: str = "tbhbdev",
    dry_run: bool = False,
) -> Json:
    """Close an issue, clear Work status, retain category, and append one note."""
    if reason not in CLOSE_STATE_REASONS:
        message = f"invalid close reason: {reason!r}"
        raise Refused(message)
    state_reason = CLOSE_STATE_REASONS[reason]
    api = _client(client, f"{ref.owner}/{ref.repo}", projects=True)
    issue = api.rest("GET", ref.path)
    evidence: dict[str, str] = {}

    def validate(pending: Sequence[str]) -> None:
        if "close_issue" in pending:
            _validate_close_evidence(
                (api, ref, issue), reason, merged_pr, duplicate_of, evidence
            )
        if comment is not None and "add_comment" in pending:
            repo = f"{ref.owner}/{ref.repo}"
            _check_text(
                api, comment, "issue comment", _visibility(api, repo), repo=repo
            )

    def build_note() -> str:
        lines = [f"Closed ({reason})."]
        if comment:
            lines.append(comment)
        if "pr" in evidence:
            lines.append(
                f"Merged PR: {evidence['pr']} (merged by {evidence['merger']})"
            )
        if "surviving" in evidence:
            lines.append(f"Duplicate of: {evidence['surviving']}")
        return _format_note(lines, actor)

    def apply_step(step: str) -> Mapping[str, str | int] | None:
        if step == "clear_work_status":
            _apply_work_status(api, ref, issue, None, caller=caller)
            return {"category": reason, "state_reason": state_reason}
        api.rest("PATCH", ref.path, {"state": "closed", "state_reason": state_reason})
        _audit(ref, "close_issue", caller=caller)
        return None

    return _run_transition(
        (api, ref),
        (
            "close_issue",
            {
                "reason": reason,
                "comment": comment,
                "merged_pr": merged_pr,
                "duplicate_of": duplicate_of,
                "actor": actor,
            },
            ("clear_work_status", "close_issue", "add_comment"),
        ),
        (validate, apply_step, build_note),
        {
            "issue": ref.issue_id,
            "state": "closed",
            "category": reason,
            "state_reason": state_reason,
            "work_status": None,
        },
        request=request,
        caller=caller,
        dry_run=dry_run,
    )


check_text = _check_text
resolve_client = _client
