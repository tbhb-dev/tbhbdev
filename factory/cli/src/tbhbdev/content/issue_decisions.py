"""Amend, supersede, withdraw, and expire Decision issue rulings."""

import argparse
import json
import subprocess  # nosec B404
import sys
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, NoReturn, cast, override
from uuid import uuid4

from tbhbdev.content import issue_journal, issue_work_notes
from tbhbdev.content.issue_client import CheckText, Client, IssueRef
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content_decision_record import DECISION_TYPE, DecisionRecord
from tbhbdev.content_model import (
    Json,
    Refused,
    render_issue_body,
    split_issue_record,
)
from tbhbdev.userconfig import ConfigError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

type ResolveClient = Callable[..., Client]

_ACTIVE_STATUSES = frozenset({"active", "decided"})
_SUCCESSOR_STATUSES = frozenset({"proposed", "decided", "active"})
_DECISION_STEPS: dict[bool, tuple[str, ...]] = {
    True: ("write_target", "write_successor", "add_note", "verify_pair"),
    False: ("write_target", "add_note"),
}
_OPERATIONS: dict[str, tuple[bool, str | None, str | None, str | None]] = {
    "supersede": (True, "supersedes", "superseded_by", "superseded"),
    "amend": (True, "amends", "amended_by", None),
    "withdraw": (False, None, None, "revoked"),
    "expire": (False, None, None, "deprecated"),
}
_VERBS = frozenset(_OPERATIONS)


@dataclass(frozen=True)
class DecisionOptions:
    """Options for ruling lifecycle mutations."""

    actor: str = "@tbhb"
    client: Client | None = None
    caller: str = "tbhbdev"
    dry_run: bool = False
    request_id: str | None = None


def _parse_decision(
    api: Client, ref: IssueRef
) -> tuple[Json, str, Json, DecisionRecord]:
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


def _is_operator_ruling(record: DecisionRecord, values: Mapping[str, object]) -> bool:
    basis = values.get("authority_basis")
    if not isinstance(basis, dict):
        return False
    evidence, kind = basis.get("evidence"), basis.get("kind")
    if not isinstance(evidence, str) or evidence not in record.basis:
        return False
    return kind == "pre-authorization" or (
        kind == "operator-direct" and record.decided_by in {"tbhb", "@tbhb"}
    )


def _check_cycle(
    api: Client,
    target_ref: IssueRef,
    target_rec: DecisionRecord,
    successor_rec: DecisionRecord,
) -> None:
    if successor_rec.id in (
        *target_rec.links.supersedes,
        *target_rec.links.amends,
    ) or target_rec.id in (
        *successor_rec.links.superseded_by,
        *successor_rec.links.amended_by,
    ):
        msg = "the link would form a cycle"
        raise Refused(msg)
    seen = {target_rec.id}
    pending = [*target_rec.links.supersedes, *target_rec.links.amends]
    while pending:
        node_id = pending.pop()
        if node_id == successor_rec.id:
            msg = "the link would form a cycle"
            raise Refused(msg)
        if node_id in seen:
            continue
        seen.add(node_id)
        _, _, raw_num = node_id.partition(":")
        if raw_num.isdigit():
            with suppress(
                Refused, OSError, KeyError, ValueError, subprocess.SubprocessError
            ):
                _, _, _, rec = _parse_decision(
                    api, IssueRef(target_ref.owner, target_ref.repo, int(raw_num))
                )
                pending.extend((*rec.links.supersedes, *rec.links.amends))


def _with_link(values: Json, direction: str, link_id: str) -> Json:
    links = dict(cast("Mapping[str, object]", values.get("links") or {}))
    existing = list(cast("Sequence[str]", links.get(direction) or ()))
    if link_id not in existing:
        existing.append(link_id)
    return {**values, "links": {**links, direction: existing}}


def _effective_date(raw: str | None, decided: str) -> str:
    effective = raw or datetime.now(UTC).date().isoformat()
    try:
        eff_date = date.fromisoformat(effective)
    except ValueError as exc:
        msg = f"invalid effective date: {effective!r}"
        raise Refused(msg) from exc
    if eff_date < date.fromisoformat(decided):
        msg = f"effective date {effective} precedes ruling date {decided}"
        raise Refused(msg)
    return effective


def _note_text(
    action: str,
    effective: str,
    reason: str,
    successor: tuple[IssueRef, DecisionRecord] | None,
    marker: str,
) -> str:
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


def _record_body(
    prose: str,
    base: Json,
    link: tuple[str, str] | None,
    pending_list: Sequence[str] | None,
    extra: Mapping[str, object] | None = None,
) -> str:
    vals = _with_link(base, *link) if link else dict(base)
    if extra:
        vals.update(extra)
    if pending_list:
        vals["pending_steps"] = list(pending_list)
    else:
        vals.pop("pending_steps", None)
    return render_issue_body(prose, vals)


def _clear_pending(api: Client, ref: IssueRef, caller: str, action: str) -> None:
    _, prose, vals, _ = _parse_decision(api, ref)
    if "pending_steps" in vals:
        api.rest("PATCH", ref.path, {"body": _record_body(prose, vals, None, None)})
        _audit(ref, f"{action}_clear_pending", "pass", caller=caller)


def _validate_pair(
    action: str,
    target: tuple[IssueRef, Client, Json, Json, DecisionRecord, str],
    successor: tuple[IssueRef, Client, Json, str, Json, DecisionRecord],
    pair_ctx: tuple[tuple[str, str] | None, Sequence[str], CheckText],
) -> None:
    t_ref, t_api, t_issue, t_vals, t_rec, t_vis = target
    s_ref, s_api, s_issue, s_prose, s_vals, s_rec = successor
    s_link, pending, check_text = pair_ctx
    if t_ref == s_ref or t_issue.get("id") == s_issue.get("id") or t_rec.id == s_rec.id:
        msg = f"{s_ref.issue_id} cannot {action} itself"
        raise Refused(msg)
    if "write_successor" in pending and (
        s_rec.status not in _SUCCESSOR_STATUSES or s_vals.get("pending_steps")
    ):
        msg = f"successor {s_ref.issue_id} is inactive or has pending steps"
        raise Refused(msg)
    if "write_target" in pending:
        _check_cycle(t_api, t_ref, t_rec, s_rec)
    if date.fromisoformat(s_rec.dates.decided) < date.fromisoformat(
        t_rec.dates.decided
    ):
        msg = (
            f"successor date {s_rec.dates.decided} precedes "
            f"ruling date {t_rec.dates.decided}"
        )
        raise Refused(msg)
    if _is_operator_ruling(t_rec, t_vals) and not _is_operator_ruling(s_rec, s_vals):
        msg = f"unauthorized {action} of operator ruling {t_ref.issue_id}"
        raise Refused(msg)
    s_repo = f"{s_ref.owner}/{s_ref.repo}"
    s_vis = (
        t_vis if s_repo == f"{t_ref.owner}/{t_ref.repo}" else _visibility(s_api, s_repo)
    )
    if t_vis == "PRIVATE" and s_vis != "PRIVATE":
        msg = f"a public successor cannot link to private ruling {t_ref.issue_id}"
        raise Refused(msg)
    check_text(
        s_api,
        _record_body(s_prose, s_vals, s_link, None),
        "issue body",
        s_vis,
        repo=s_repo,
    )


def _validate_update(
    action: str,
    target_ctx: tuple[
        IssueRef, Client, Json, str, Json, DecisionRecord, tuple[str, str] | None, Json
    ],
    successor: tuple[IssueRef, Client, tuple[Json, str, Json, DecisionRecord]] | None,
    meta: tuple[tuple[str, str] | None, str, str, str, Sequence[str]],
    check_text: CheckText,
) -> None:
    target, target_api, t_issue, t_prose, t_vals, t_rec, t_link, t_extra = target_ctx
    s_link, effective, reason, actor, pending = meta
    if "write_target" in pending and (
        t_rec.status not in _ACTIVE_STATUSES or t_vals.get("pending_steps")
    ):
        msg = f"cannot {action} inactive or pending decision {target.issue_id}"
        raise Refused(msg)
    t_repo = f"{target.owner}/{target.repo}"
    t_vis = _visibility(target_api, t_repo)
    if successor is not None:
        s_ref, s_api, s_data = successor
        _validate_pair(
            action,
            (target, target_api, t_issue, t_vals, t_rec, t_vis),
            (s_ref, s_api, *s_data),
            (s_link, pending, check_text),
        )
    elif _is_operator_ruling(t_rec, t_vals) and actor not in {"tbhb", "@tbhb"}:
        msg = f"unauthorized {action} of operator ruling {target.issue_id}"
        raise Refused(msg)
    check_text(
        target_api,
        _record_body(t_prose, t_vals, t_link, None, t_extra),
        "issue body",
        t_vis,
        repo=t_repo,
    )
    s_note = (successor[0], successor[2][3]) if successor else None
    note = _note_text(action, effective, reason, s_note, "dry-run")
    check_text(target_api, note, "issue comment", t_vis, repo=t_repo)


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
            _record_body(t_prose, t_vals, t_link, rem, t_extra),
            ("write_target", f"{action}_target", caller),
            (journal, receipt, target.issue_id),
        )
    if successor_ctx is not None and "write_successor" in pending:
        s_ref, s_api, s_prose, s_vals, s_link, _ = successor_ctx
        rem = [s for s in pending if s not in ("write_target", "write_successor")]
        receipt = _step_write_endpoint(
            s_ref,
            s_api,
            _record_body(s_prose, s_vals, s_link, rem),
            ("write_successor", f"{action}_successor", caller),
            (journal, receipt, target.issue_id),
        )
    return receipt


def _apply_steps(
    target_ctx: tuple[IssueRef, Client, str, Json, tuple[str, str] | None, Json],
    successor_ctx: tuple[
        IssueRef, Client, str, Json, tuple[str, str] | None, DecisionRecord
    ]
    | None,
    ids: tuple[str, str, str | None, str | None],
    meta: tuple[str, str, str, tuple[str, ...]],
    state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None,
) -> None:
    target, target_api, _, _, _, _ = target_ctx
    t_id, effective, forward, inverse = ids
    action, reason, caller, steps = meta
    journal, receipt = state or (None, None)
    if receipt is not None and not receipt.pending_steps:
        return
    pending = receipt.pending_steps if receipt is not None else steps
    marker = receipt.opaque_marker if receipt is not None else uuid4().hex
    s_note = (successor_ctx[0], successor_ctx[5]) if successor_ctx else None
    note_body = _note_text(action, effective, reason, s_note, marker)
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
        _, _, _, latest_t = _parse_decision(target_api, target)
        _, _, _, latest_s = _parse_decision(s_api, s_ref)
        if s_rec.id not in cast(
            "Sequence[str]", getattr(latest_t.links, inverse)
        ) or t_id not in cast("Sequence[str]", getattr(latest_s.links, forward)):
            msg = "decision link pair verification failed"
            raise Refused(msg)
        _clear_pending(target_api, target, caller, action)
        _clear_pending(s_api, s_ref, caller, action)
        _audit(target, f"{action}_verify", "pass", caller=caller)
        _advance(journal, receipt, "verify_pair", target.issue_id)


def _target_extra(
    action: str,
    target_status: str | None,
    t_vals: Json,
    meta: tuple[str, str, bool],
) -> Json:
    effective, reason, paired = meta
    if not paired and not reason.strip():
        msg = f"{action} requires a non-empty reason"
        raise Refused(msg)
    extra: Json = {}
    if target_status is not None:
        dates = dict(cast("Mapping[str, object]", t_vals.get("dates") or {}))
        extra.update(status=target_status, dates={**dates, "closed": effective})
    if not paired:
        extra.update(reason=reason.strip(), effective_date=effective)
    return extra


def _request_ctx(request_id: str | None) -> nullcontext[None]:
    if issue_journal.current_request.get() is not None:
        return nullcontext()
    return cast(
        "nullcontext[None]",
        issue_journal.IssueJournal().request(request_id or uuid4().hex),
    )


def update_decision(
    action: str,
    target: IssueRef,
    successor: IssueRef | None,
    ops: tuple[ResolveClient, CheckText],
    meta: tuple[str, str | None, DecisionOptions | None],
) -> Json:
    """Validate, journal, and execute a Decision lifecycle mutation."""
    resolve_client, check_text = ops
    reason, effective_date, opts = meta
    opts = opts or DecisionOptions()
    paired, forward, inverse, target_status = _OPERATIONS[action]
    target_api = resolve_client(
        opts.client, f"{target.owner}/{target.repo}", app="requests"
    )
    s_api = (
        resolve_client(
            opts.client, f"{successor.owner}/{successor.repo}", app="requests"
        )
        if successor
        else None
    )
    t_issue, t_prose, t_vals, t_rec = _parse_decision(target_api, target)
    s_data = _parse_decision(cast("Client", s_api), successor) if successor else None
    effective = _effective_date(effective_date, t_rec.dates.decided)
    t_extra = _target_extra(action, target_status, t_vals, (effective, reason, paired))
    t_link = (inverse, s_data[3].id) if inverse and s_data else None
    s_link = (forward, t_rec.id) if forward else None
    s_info = (
        (successor, cast("Client", s_api), s_data) if successor and s_data else None
    )
    steps = _DECISION_STEPS[paired]
    out: Json = {
        "dry_run": opts.dry_run,
        "operation": action,
        "target": target.issue_id,
        "effective_date": effective,
        **({"successor": successor.issue_id} if successor else {}),
    }
    t_ctx = (target, target_api, t_issue, t_prose, t_vals, t_rec, t_link, t_extra)
    if opts.dry_run:
        _validate_update(
            action,
            t_ctx,
            s_info,
            (s_link, effective, reason, opts.actor, steps),
            check_text,
        )
        return out
    refs = (target, successor) if successor else (target,)
    inputs: Json = {
        "op": action,
        "target": target.issue_id,
        "successor": successor.issue_id if successor else None,
        "effective_date": effective,
        "reason": reason,
    }
    s_ctx = (
        (successor, cast("Client", s_api), s_data[1], s_data[2], s_link, s_data[3])
        if successor and s_data
        else None
    )
    with (
        _request_ctx(opts.request_id),
        issue_journal.write_request(
            refs,
            f"decision_{action}",
            inputs,
            steps,
            lambda p: _validate_update(
                action,
                t_ctx,
                s_info,
                (s_link, effective, reason, opts.actor, p),
                check_text,
            ),
        ) as state,
    ):
        _apply_steps(
            (target, target_api, t_prose, t_vals, t_link, t_extra),
            s_ctx,
            (t_rec.id, effective, forward, inverse),
            (action, reason, opts.caller, steps),
            state,
        )
    return out


class _UsageError(Exception):
    """Invalid command-line usage."""


class _Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise argparse.ArgumentTypeError(msg)
    return raw


def _require_ref(raw: str, parse_ref: Callable[[str], IssueRef | None]) -> IssueRef:
    ref = parse_ref(raw)
    if ref is None:
        msg = f"expected owner/repo#N, got {raw!r}"
        raise _UsageError(msg)
    return ref


def run_cli(
    argv: list[str],
    prog: str,
    parse_ref: Callable[[str], IssueRef | None],
    handlers: tuple[
        Callable[..., Json],
        Callable[..., Json],
        Callable[..., Json],
        Callable[..., Json],
    ],
) -> int:
    """Parse and run supersede, amend, withdraw, or expire."""
    supersede_fn, amend_fn, withdraw_fn, expire_fn = handlers
    parser = _Parser(
        prog=prog, description="Amend, supersede, withdraw, or expire a ruling."
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    for verb in sorted(_VERBS):
        cmd = sub.add_parser(verb)
        cmd.add_argument("id", type=_non_blank)
        cmd.add_argument("--date", type=_non_blank, default=None)
        cmd.add_argument("--dry-run", action="store_true")
        cmd.add_argument("--request-id", type=_non_blank, default=None)
        if verb in {"supersede", "amend"}:
            cmd.add_argument("--by", required=True, type=_non_blank)
            cmd.add_argument("--reason", default="")
        else:
            cmd.add_argument("--reason", required=True, type=_non_blank)
            cmd.add_argument("--actor", type=_non_blank, default="@tbhb")
    try:
        args = parser.parse_args(argv)
        target = _require_ref(args.id, parse_ref)
        opts = DecisionOptions(
            actor=getattr(args, "actor", "@tbhb"),
            dry_run=args.dry_run,
            request_id=args.request_id,
        )
        if args.verb in {"supersede", "amend"}:
            fn = supersede_fn if args.verb == "supersede" else amend_fn
            out = fn(
                target,
                _require_ref(args.by, parse_ref),
                reason=args.reason,
                effective_date=args.date,
                opts=opts,
            )
        else:
            fn = withdraw_fn if args.verb == "withdraw" else expire_fn
            out = fn(target, args.reason, effective_date=args.date, opts=opts)
    except (_UsageError, argparse.ArgumentTypeError, Refused, ConfigError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1 if isinstance(exc, Refused) else 64
    except (
        ValueError,
        TypeError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 0
