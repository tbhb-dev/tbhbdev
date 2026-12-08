"""Withdraw and expire Decision issue rulings with journaled notes."""

import argparse
import json
import subprocess  # nosec B404
import sys
from contextlib import nullcontext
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
_STATUS_FOR = {"withdraw": "revoked", "expire": "deprecated"}
_STEPS = ("write_target", "add_note")


@dataclass(frozen=True)
class DecisionOptions:
    """Options for ruling lifecycle mutations."""

    actor: str = "@tbhb"
    client: Client | None = None
    caller: str = "tbhbdev"
    dry_run: bool = False
    request_id: str | None = None


def _parse_decision(api: Client, ref: IssueRef) -> tuple[str, Json, DecisionRecord]:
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
    return prose, dict(values), DecisionRecord.from_dict(values)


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


def _note_text(action: str, effective: str, reason: str, marker: str) -> str:
    verb = "Withdrawn" if action == "withdraw" else "Expired"
    return (
        f"{verb} effective {effective}. Reason: {reason.strip()}"
        f"\n\n<!-- tbhbdev-note:{marker} -->"
    )


def _validate(
    action: str,
    target_ctx: tuple[IssueRef, Client, Json, DecisionRecord, str],
    meta: tuple[str, str, Sequence[str]],
    check_text: CheckText,
) -> None:
    target, api, t_vals, t_rec, body = target_ctx
    actor, note, pending = meta
    if "write_target" in pending and (
        t_rec.status not in _ACTIVE_STATUSES or t_vals.get("pending_steps")
    ):
        msg = f"cannot {action} inactive or pending decision {target.issue_id}"
        raise Refused(msg)
    if _is_operator_ruling(t_rec, t_vals) and actor not in {"tbhb", "@tbhb"}:
        msg = f"unauthorized {action} of operator ruling {target.issue_id}"
        raise Refused(msg)
    repo = f"{target.owner}/{target.repo}"
    vis = _visibility(api, repo)
    check_text(api, body, "issue body", vis, repo=repo)
    check_text(api, note, "issue comment", vis, repo=repo)


def _advance(
    journal: issue_journal.IssueJournal | None,
    receipt: issue_journal.IssueReceipt | None,
    step: str,
    issue_id: str,
) -> issue_journal.IssueReceipt | None:
    return journal.advance(receipt, step, issue_id) if journal and receipt else receipt


def _apply(
    action: str,
    target_ctx: tuple[IssueRef, Client, str, str, str],
    meta: tuple[str, str, str],
    state: tuple[issue_journal.IssueJournal, issue_journal.IssueReceipt] | None,
) -> None:
    target, api, body, effective, reason = target_ctx
    caller = meta[2]
    journal, receipt = state or (None, None)
    if receipt is not None and not receipt.pending_steps:
        return
    pending = receipt.pending_steps if receipt is not None else _STEPS
    marker = receipt.opaque_marker if receipt is not None else uuid4().hex
    note_body = _note_text(action, effective, reason, marker)
    if "write_target" in pending:
        api.rest("PATCH", target.path, {"body": body})
        _audit(target, f"{action}_target", "pass", caller=caller)
        receipt = _advance(journal, receipt, "write_target", target.issue_id)
    if "add_note" in pending:
        seen = (
            receipt
            and receipt.completed_steps
            and issue_work_notes.find_comment_by_marker(api, target, note_body)
        )
        if not seen:
            api.rest("POST", f"{target.path}/comments", {"body": note_body})
            _audit(target, f"{action}_note", "pass", caller=caller)
        _advance(journal, receipt, "add_note", target.issue_id)


def update_decision(
    action: str,
    target: IssueRef,
    ops: tuple[ResolveClient, CheckText],
    meta: tuple[str, str | None, DecisionOptions | None],
) -> Json:
    """Validate, journal, and execute a withdraw or expire mutation."""
    resolve_client, check_text = ops
    reason, effective_date, opts = meta
    opts = opts or DecisionOptions()
    if not reason.strip():
        msg = f"{action} requires a non-empty reason"
        raise Refused(msg)
    api = resolve_client(opts.client, f"{target.owner}/{target.repo}", app="requests")
    prose, t_vals, t_rec = _parse_decision(api, target)
    effective = _effective_date(effective_date, t_rec.dates.decided)
    dates = dict(cast("Mapping[str, object]", t_vals.get("dates") or {}))
    vals: Json = {
        **t_vals,
        "status": _STATUS_FOR[action],
        "dates": {**dates, "closed": effective},
        "reason": reason.strip(),
        "effective_date": effective,
    }
    body = render_issue_body(prose, vals)
    out: Json = {
        "dry_run": opts.dry_run,
        "operation": action,
        "target": target.issue_id,
        "effective_date": effective,
    }
    if opts.dry_run:
        note = _note_text(action, effective, reason, "dry-run")
        _validate(
            action,
            (target, api, t_vals, t_rec, body),
            (opts.actor, note, _STEPS),
            check_text,
        )
        return out
    req_ctx = (
        nullcontext()
        if issue_journal.current_request.get() is not None
        else issue_journal.IssueJournal().request(opts.request_id or uuid4().hex)
    )
    inputs: Json = {
        "op": action,
        "target": target.issue_id,
        "effective_date": effective,
        "reason": reason,
    }
    with (
        cast("nullcontext[None]", req_ctx),
        issue_journal.write_request(
            (target,),
            f"decision_{action}",
            inputs,
            _STEPS,
            lambda p: _validate(
                action,
                (target, api, t_vals, t_rec, body),
                (opts.actor, _note_text(action, effective, reason, "dry-run"), p),
                check_text,
            ),
        ) as state,
    ):
        _apply(
            action,
            (target, api, body, effective, reason),
            (opts.actor, opts.caller, opts.caller),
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
    if (target := parse_ref(raw)) is None:
        msg = f"expected owner/repo#N, got {raw!r}"
        raise _UsageError(msg)
    return target


def run_cli(
    argv: list[str],
    prog: str,
    parse_ref: Callable[[str], IssueRef | None],
    handlers: tuple[Callable[..., Json], Callable[..., Json]],
) -> int:
    """Parse and run withdraw or expire."""
    sub_argv = argv[1:] if argv[:1] == ["decision"] else argv
    sub_prog = f"{prog} decision" if argv[:1] == ["decision"] else prog
    withdraw_fn, expire_fn = handlers
    parser = _Parser(prog=sub_prog, description="Withdraw or expire a ruling.")
    sub = parser.add_subparsers(dest="verb", required=True)
    for verb in ("expire", "withdraw"):
        cmd = sub.add_parser(verb)
        cmd.add_argument("id", type=_non_blank)
        cmd.add_argument("--reason", required=True, type=_non_blank)
        cmd.add_argument("--date", type=_non_blank, default=None)
        cmd.add_argument("--actor", type=_non_blank, default="@tbhb")
        cmd.add_argument("--dry-run", action="store_true")
        cmd.add_argument("--request-id", type=_non_blank, default=None)
    try:
        args = parser.parse_args(sub_argv)
        target = _require_ref(args.id, parse_ref)
        opts = DecisionOptions(
            actor=args.actor, dry_run=args.dry_run, request_id=args.request_id
        )
        fn = withdraw_fn if args.verb == "withdraw" else expire_fn
        out = fn(target, args.reason, effective_date=args.date, opts=opts)
    except (_UsageError, argparse.ArgumentTypeError, Refused, ConfigError) as exc:
        print(f"{sub_prog}: {exc}", file=sys.stderr)
        return 1 if isinstance(exc, Refused) else 64
    except (
        ValueError,
        TypeError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"{sub_prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 0
