"""Step execution and record helpers for Decision lifecycle mutations."""

from typing import TYPE_CHECKING, cast
from uuid import uuid4

from tbhbdev.content import issue_journal, issue_work_notes
from tbhbdev.content.issue_client import Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content_decision_record import DECISION_TYPE, DecisionRecord
from tbhbdev.content_model import (
    Json,
    Refused,
    render_issue_body,
    split_issue_record,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def parse_decision(
    api: Client, ref: IssueRef
) -> tuple[Json, str, Json, DecisionRecord]:
    """Read and validate a Decision issue and its trailing record."""
    issue = api.rest("GET", ref.path)
    if "pull_request" in issue:
        msg = f"{ref.issue_id} is a pull request, not a Decision issue"
        raise Refused(msg)
    kind = issue.get("type")
    if isinstance(kind, dict) and kind.get("name") != DECISION_TYPE:
        msg = f"{ref.issue_id} is not a {DECISION_TYPE} issue"
        raise Refused(msg)
    prose, values = split_issue_record(str(issue.get("body") or ""))
    if values is None:
        msg = f"{ref.issue_id} has no decision record"
        raise Refused(msg)
    return issue, prose, dict(values), DecisionRecord.from_dict(values)


def _with_link(values: Json, direction: str, link_id: str) -> Json:
    links = dict(cast("Mapping[str, object]", values.get("links") or {}))
    existing = list(cast("Sequence[str]", links.get(direction) or ()))
    if link_id not in existing:
        existing.append(link_id)
    return {**values, "links": {**links, direction: existing}}


def record_body(
    prose: str,
    base: Json,
    link: tuple[str, str] | None,
    pending_list: Sequence[str] | None,
    extra: Mapping[str, object] | None = None,
) -> str:
    """Render an updated Decision issue body with links and optional pending steps."""
    vals = _with_link(base, *link) if link else dict(base)
    if extra:
        vals.update(extra)
    if pending_list:
        vals["pending_steps"] = list(pending_list)
    else:
        vals.pop("pending_steps", None)
    return render_issue_body(prose, vals)


def note_text(
    action: str,
    effective: str,
    reason: str,
    successor: tuple[IssueRef, DecisionRecord] | None,
    marker: str,
) -> str:
    """Format a dated lifecycle comment with an idempotency marker."""
    verb = {
        "supersede": "Superseded",
        "amend": "Amended",
        "withdraw": "Withdrawn",
        "expire": "Expired",
    }[action]
    by = f" by {successor[0].issue_id} ({successor[1].id})" if successor else ""
    detail = f" Reason: {reason.strip()}" if reason.strip() else ""
    return (
        f"{verb}{by} effective {effective}.{detail}\n\n<!-- tbhbdev-note:{marker} -->"
    )


def _clear_pending(api: Client, ref: IssueRef, caller: str, action: str) -> None:
    _, prose, vals, _ = parse_decision(api, ref)
    if "pending_steps" in vals:
        api.rest("PATCH", ref.path, {"body": record_body(prose, vals, None, None)})
        _audit(ref, f"{action}_clear_pending", "pass", caller=caller)


def _advance(
    journal: issue_journal.IssueJournal | None,
    receipt: issue_journal.IssueReceipt | None,
    step: str,
    issue_id: str,
) -> issue_journal.IssueReceipt | None:
    return journal.advance(receipt, step, issue_id) if journal and receipt else receipt


def _step_write_endpoint(
    ref: IssueRef,
    api: Client,
    body: str,
    step: tuple[str, str, str],
    journal_ctx: tuple[
        issue_journal.IssueJournal | None, issue_journal.IssueReceipt | None, str
    ],
) -> issue_journal.IssueReceipt | None:
    step_name, audit_verb, caller = step
    journal, receipt, target_id = journal_ctx
    api.rest("PATCH", ref.path, {"body": body})
    _audit(ref, audit_verb, "pass", caller=caller)
    return _advance(journal, receipt, step_name, target_id)


def _apply_endpoint_writes(
    target_ctx: tuple[IssueRef, Client, str, Json, tuple[str, str] | None, Json],
    successor_ctx: tuple[
        IssueRef, Client, str, Json, tuple[str, str] | None, DecisionRecord
    ]
    | None,
    pending: Sequence[str],
    meta: tuple[str, str],
    state: tuple[issue_journal.IssueJournal | None, issue_journal.IssueReceipt | None],
) -> issue_journal.IssueReceipt | None:
    target, target_api, t_prose, t_vals, t_link, t_extra = target_ctx
    action, caller = meta
    journal, receipt = state
    if "write_target" in pending:
        rem = [s for s in pending if s != "write_target"] if successor_ctx else None
        receipt = _step_write_endpoint(
            target,
            target_api,
            record_body(t_prose, t_vals, t_link, rem, t_extra),
            ("write_target", f"{action}_target", caller),
            (journal, receipt, target.issue_id),
        )
    if successor_ctx is not None and "write_successor" in pending:
        s_ref, s_api, s_prose, s_vals, s_link, _ = successor_ctx
        rem = [s for s in pending if s not in ("write_target", "write_successor")]
        receipt = _step_write_endpoint(
            s_ref,
            s_api,
            record_body(s_prose, s_vals, s_link, rem),
            ("write_successor", f"{action}_successor", caller),
            (journal, receipt, target.issue_id),
        )
    return receipt


def apply_steps(
    target_ctx: tuple[IssueRef, Client, str, Json, tuple[str, str] | None, Json],
    successor_ctx: tuple[
        IssueRef, Client, str, Json, tuple[str, str] | None, DecisionRecord
    ]
    | None,
    ids: tuple[str, str, str | None, str | None],
    meta: tuple[str, str, str, tuple[str, ...]],
    state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None,
) -> None:
    """Execute pending Decision mutation steps and verify symmetric links."""
    target, target_api, _, _, _, _ = target_ctx
    t_id, effective, forward, inverse = ids
    action, reason, caller, steps = meta
    journal, receipt = state or (None, None)
    if receipt is not None and not receipt.pending_steps:
        return
    pending = receipt.pending_steps if receipt is not None else steps
    marker = receipt.opaque_marker if receipt is not None else uuid4().hex
    s_note = (successor_ctx[0], successor_ctx[5]) if successor_ctx else None
    note_body = note_text(action, effective, reason, s_note, marker)
    receipt = _apply_endpoint_writes(
        target_ctx, successor_ctx, pending, (action, caller), (journal, receipt)
    )
    if "add_note" in pending:
        seen = (
            receipt
            and receipt.completed_steps
            and issue_work_notes.find_comment_by_marker(target_api, target, note_body)
        )
        if not seen:
            target_api.rest("POST", f"{target.path}/comments", {"body": note_body})
            _audit(target, f"{action}_note", "pass", caller=caller)
        receipt = _advance(journal, receipt, "add_note", target.issue_id)
    if successor_ctx and forward and inverse and "verify_pair" in pending:
        s_ref, s_api, _, _, _, s_rec = successor_ctx
        _, _, _, latest_t = parse_decision(target_api, target)
        _, _, _, latest_s = parse_decision(s_api, s_ref)
        if s_rec.id not in cast(
            "Sequence[str]", getattr(latest_t.links, inverse)
        ) or t_id not in cast("Sequence[str]", getattr(latest_s.links, forward)):
            msg = "decision link pair verification failed"
            raise Refused(msg)
        _clear_pending(target_api, target, caller, action)
        _clear_pending(s_api, s_ref, caller, action)
        _audit(target, f"{action}_verify", "pass", caller=caller)
        _advance(journal, receipt, "verify_pair", target.issue_id)
