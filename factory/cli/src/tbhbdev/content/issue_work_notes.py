"""Format, validate, and durably append issue work-note comments."""

import re
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from tbhbdev.content import issue_journal
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_model import Json, Refused, normalize
from tbhbdev.content_vet import SCHEMAS, CheckResult, format_refusal

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

WORK_NOTE_KINDS = ("update", "evidence", "handoff", "blocker", "decision", "answer")

_WORK_NOTE = Path(__file__).resolve().parents[1] / "pm"


@dataclass(frozen=True)
class WorkNote:
    """An append request and the attribution supplied for its source."""

    text: str
    kind: str | None
    corrects: int | None
    original: tuple[str | None, str | None]
    request: tuple[str, int | None]


def _work_note_body(
    api: Client, ref: IssueRef, note: WorkNote, vet: Callable[..., CheckResult]
) -> str:
    template = (_WORK_NOTE / "templates/work-note.txt").read_text(encoding="utf-8")
    text = template.replace("{{note}}", note.text.strip()).strip()
    draft = normalize(text, object="issue-comment", variant="work-note", metadata={})
    schema = _WORK_NOTE / "schemas/issue-comment.work-note.cue"
    checked = vet(draft, SCHEMAS, variant_schema=schema, definition="#Variant")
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


def find_comment_by_marker(
    api: Client, ref: IssueRef, marked_body: object
) -> Json | None:
    """Return the first issue comment whose body matches marked_body, or None."""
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
    if (found := find_comment_by_marker(api, ref, marked_body)) is not None:
        return found
    message = "work note outcome is uncertain because its marker was not found"
    raise RuntimeError(message)


def add_work_note(
    ref: IssueRef,
    note: WorkNote,
    context: tuple[Client, str],
    checks: tuple[CheckText, Callable[..., CheckResult]],
    *,
    dry_run: bool = False,
) -> Json:
    """Validate, scan, and durably append a work-note comment."""
    api, caller = context
    check_text, vet = checks
    repo = f"{ref.owner}/{ref.repo}"
    body = _work_note_body(api, ref, note, vet)

    def payload(opaque: str, *, check_correction: bool) -> Json:
        text = f"{body}\n\n<!-- tbhbdev-note:{opaque} -->"
        check_text(api, text, "issue comment", _visibility(api, repo), repo=repo)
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


def update_comment(
    ref: IssueRef,
    comment_id: int,
    body: str,
    context: tuple[Client, str],
    check_text: CheckText,
) -> Json | None:
    """Validate and patch an existing issue comment."""
    api, caller = context
    payload: Json = {"body": body}
    repo = f"{ref.owner}/{ref.repo}"
    path = f"/repos/{repo}/issues/comments/{comment_id}"

    def validate(_pending: Sequence[str]) -> None:
        check_text(api, body, "issue comment", _visibility(api, repo), repo=repo)

    with issue_journal.write_request(
        (ref,),
        "update_comment",
        {"comment_id": comment_id, **payload},
        ("update_comment",),
        validate,
    ) as state:
        journal, receipt = state or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return None
        api.rest("PATCH", path, payload)
        _audit(ref, "update_comment", "pass", caller=caller)
        if journal is not None and receipt is not None:
            journal.advance(receipt, "update_comment", ref.issue_id)
    return None
