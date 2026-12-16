"""Format, validate, and durably append issue work-note comments."""

import re
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue_client import (
    CalledProcessError,
    CheckText,
    Client,
    IssueRef,
    rejected,
)
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.model import Refused, normalize
from tbhbdev.content.vet import SCHEMAS, CheckResult, format_refusal
lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from collections.abc import Callable

WORK_NOTE_KINDS = ("update", "evidence", "handoff", "blocker", "decision", "answer")

_WORK_NOTE = Path(__file__).resolve().parents[2] / "pm"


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
    schema = SCHEMAS / "issue-comment.work-note.cue"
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


def post_marked_comment(
    api: Client, ref: IssueRef, marked: str, caller: str, *, existing: bool
) -> int:
    """Post a marked issue comment or return its existing ID on retry."""
    if existing and (found := find_comment_by_marker(api, ref, marked)) is not None:
        return cast("int", found["id"])
    created = api.rest("POST", f"{ref.path}/comments", {"body": marked})
    _audit(ref, "add_comment", "pass", caller=caller)
    return cast("int", created["id"])


def _pending_work_note(
    api: Client,
    ref: IssueRef,
    existing: issue_journal.IssueReceipt | None,
    marked_body: object,
) -> Json | None:
    if existing is None or existing.status != "pending":
        return None
    result = find_comment_by_marker(api, ref, marked_body)
    if result is None:
        message = "work note outcome is uncertain because its marker was not found"
        raise RuntimeError(message)
    return result


def _resume_failed_work_note(
    api: Client,
    ref: IssueRef,
    state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt, str],
    digest: str,
    payload: Callable[..., Json],
) -> tuple[issue_journal.IssueReceipt, Json, Json | None]:
    journal, existing, step = state
    journal.check_failed(existing, digest, ref.issue_id)
    outgoing = payload(existing.opaque_marker, check_correction=False)
    result = find_comment_by_marker(api, ref, outgoing["body"])
    if result is not None:
        return existing, outgoing, result
    with journal.reservation(digest, (step,), ref.issue_id) as receipt:
        pass
    return receipt, outgoing, None


def _send_work_note(
    api: Client,
    ref: IssueRef,
    outgoing: Json,
    state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt, str],
    *,
    result: Json | None = None,
) -> int:
    journal, receipt, step = state
    if result is None:
        try:
            result = api.rest("POST", f"{ref.path}/comments", outgoing)
        except (CalledProcessError, Refused) as exc:
            if isinstance(exc, Refused) or rejected(exc):
                journal.fail(receipt, step, ref.issue_id)
            raise
    number = result.get("id")
    if type(number) is not int or number <= 0:
        message = "work note outcome is uncertain: GitHub returned no comment ID"
        raise ValueError(message)
    return number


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
        if existing is not None and existing.status == "failed":
            receipt, outgoing, result = _resume_failed_work_note(
                api, ref, (journal, existing, step), digest, payload
            )
        else:
            with journal.reservation(digest, (step,), ref.issue_id) as receipt:
                if receipt.status == "completed":
                    return {"id": receipt.data["comment_id"]}
                outgoing = payload(
                    receipt.opaque_marker, check_correction=existing is None
                )
            result = _pending_work_note(api, ref, existing, outgoing["body"])
        number = _send_work_note(
            api,
            ref,
            outgoing,
            (journal, receipt, step),
            result=result,
        )
        _audit(ref, step, "pass", caller=caller)
        journal.advance(receipt, step, ref.issue_id, data={"comment_id": number})
        return {"id": number}
