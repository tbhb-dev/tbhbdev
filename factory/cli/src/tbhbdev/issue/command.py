"""Issue staging, audit, read, and write commands."""

import argparse
import json
import subprocess  # nosec B404
import sys
from argparse import ArgumentTypeError
from dataclasses import asdict
from pathlib import Path
from typing import NoReturn, cast, override
from uuid import uuid4

from tbhbdev import issue_check, userconfig
from tbhbdev.content import issue_client as client
from tbhbdev.content import issues as content
from tbhbdev.content import vet as content_vet
from tbhbdev.content.issue import (
    close_status,
    journal,
    native_status,
    plans,
    read,
    relations,
    render,
)
from tbhbdev.content.issue import transfer as issue_transfer
from tbhbdev.content.issue.read_filters import matches_alias
from tbhbdev.content.issue_client import GitHubClient, SubprocessError
from tbhbdev.issue import edit as issue_edit
from tbhbdev.issue import help as issue_help
from tbhbdev.issue import rehearse as issue_rehearse
from tbhbdev.issue import title as issue_title
from tbhbdev.support.gh_command import GHCommandError
from tbhbdev.userconfig_model import ConfigError
lazy from tbhbdev.content.issue import read_snapshot, ruling
lazy from tbhbdev.pull_request import close, issue_creation
lazy from tbhbdev.support.json import JSON

READ_VERBS = frozenset({"list", "show", "render"})
NEW_VERBS = READ_VERBS | {"update", "comment", "reopen", "transition", "view", "move"}


class _UsageError(Exception):
    """Invalid command-line usage."""


class _Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _int_at_least(raw: str, minimum: int) -> int:
    value = int(raw)
    if value < minimum:
        msg = f"expected >= {minimum}, got {raw!r}"
        raise ArgumentTypeError(msg)
    return value


def _positive_int(raw: str) -> int:
    return _int_at_least(raw, 1)


def _cursor(raw: str) -> int | str:
    return raw if raw.startswith("snap:") else _int_at_least(raw, 0)


def _non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise ArgumentTypeError(msg)
    return raw


def _add_read_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true")
    read.add_freshness_flags(parser)
    parser.add_argument("--limit", type=_positive_int, default=None)
    parser.add_argument("--cursor", type=_cursor, default=0)
    parser.set_defaults(handler=_run_read)


def _build_new_parser(prog: str) -> _Parser:
    parser = _Parser(prog=prog, description="Read and update issues.")
    sub = parser.add_subparsers(dest="verb", required=True)

    listing = sub.add_parser("list", help="List issues.")
    show = sub.add_parser("show", help="Show one issue.")
    show.add_argument("id", type=_non_blank)
    for reader in (listing, show):
        _add_read_flags(reader)
    listing.add_argument("--plan", type=_non_blank, help="Only issues in this plan.")
    listing.add_argument(
        "--layers",
        action="store_true",
        help="Show dependency layers in the local store.",
    )

    view = sub.add_parser("view", help="View a GitHub issue.")
    issue_transfer.add_flags(sub.add_parser, listing, view, _non_blank)
    render.add_render(sub.add_parser)

    update = sub.add_parser("update", help="Update an existing issue.")
    update.add_argument("--title", type=_non_blank, default=None)
    update.add_argument("--state", choices=("open", "closed"), default=None)
    comment = sub.add_parser("comment", help="Append a note to owner/repo#N.")
    comment.add_argument("--body", required=True, type=_non_blank)
    comment.add_argument("--repo", type=close.issue_repository, metavar="OWNER/REPO")
    comment.add_argument("--kind", choices=content.WORK_NOTE_KINDS)
    comment.add_argument("--corrects", type=_positive_int, metavar="COMMENT_ID")
    comment.add_argument("--original-author", type=_non_blank)
    comment.add_argument("--original-time", type=_non_blank)
    reopen = sub.add_parser("reopen", help="Reopen a closed issue.")
    transition = sub.add_parser("transition", help="Set an open issue's Work status.")
    transition.add_argument(
        "--status", choices=content.OPEN_WORK_STATUSES, required=True
    )
    transition.add_argument("--reason", type=_non_blank, required=True)
    transition.add_argument("--if-version", type=lambda raw: _int_at_least(raw, 0))
    for command in (update, comment, reopen, transition):
        command.add_argument("id", type=_non_blank)
        command.add_argument("--dry-run", action="store_true")
        command.add_argument(
            "--request-id", type=_non_blank, help="Reuse the same ID to retry a write."
        )
    for command in (update, comment, reopen):
        command.add_argument("--if-version", type=_positive_int, default=None)

    ruling.add_arguments(sub.add_parser, _non_blank)
    return parser


def _load_store(path: Path) -> JSON:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        msg = "invalid issue store format"
        raise TypeError(msg)
    return cast("JSON", data)


def _find_issue(issues: list[JSON], issue_id: str) -> JSON:
    for item in issues:
        if item.get("id") == issue_id:
            return item
    msg = f"issue {issue_id} not found"
    raise content.Refused(msg)


def _list_local(args: argparse.Namespace, store: JSON, issues: list[JSON]) -> str:
    if store.get("incomplete") is True:
        msg = "issue snapshot is incomplete"
        raise content.Refused(msg)
    selected = plans.members(issues, args.plan)
    if args.layers:
        selected = plans.dependency_layers(selected)
    if args.alias is not None:
        selected = [row for row in selected if matches_alias(row, args.alias)]
    end = args.cursor + args.limit if args.limit is not None else None
    page = selected[args.cursor : end]
    if args.json:
        return json.dumps({"issues": page})
    rows = (
        f"{row.get('id')}\t{row.get('state')}\t{row.get('title')}"
        + (f"\t{row['layer']}" if args.layers else "")
        for row in page
    )
    return "\n".join(rows) or "(no issues)"


def _run_read(args: argparse.Namespace) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
    store = _load_store(_store_path())
    if args.offline and store.get("allow_offline") is False:
        msg = "offline reads are disabled for this store"
        raise content.Refused(msg)
    issues = cast("list[JSON]", store["issues"])
    if args.verb == "list":
        return _list_local(args, store, issues)
    item = _find_issue(issues, args.id)
    if args.json:
        return json.dumps(item)
    return (
        f"{item.get('id')}: {item.get('title')}"
        f" [{item.get('state')}] (v{item.get('version')})"
    )


def _validate_patch(
    api: GitHubClient, ref: client.IssueRef, args: argparse.Namespace, current: JSON
) -> dict[str, str]:
    _check_version(args, current.get("version"))
    payload = _fields(args, current.get("state"))
    is_reopen = cast("str", args.verb) == "reopen"
    if not is_reopen:
        issue_title.scan(api, ref, payload.get("title"))
    closing = payload.get("state") == "closed"
    api.configure(f"{ref.owner}/{ref.repo}", projects=is_reopen or closing)
    if closing:
        content.close_issue(ref, "completed", client=api, dry_run=True)
    return payload


def _apply_patch_steps(
    api: GitHubClient,
    ref: client.IssueRef,
    step: str,
    state: tuple[journal.IssueJournal, journal.IssueReceipt],
    patch: tuple[str, JSON, dict[str, str]],
) -> tuple[JSON, journal.IssueReceipt]:
    ledger, receipt = state
    verb, current, desired = patch
    if not receipt.pending_steps:
        return api.rest("GET", ref.path), receipt
    reopening = verb == "reopen"
    if step in receipt.pending_steps and any(
        current.get(k) != v for k, v in desired.items()
    ):
        current = api.rest("PATCH", ref.path, dict(desired))
        client.audit(ref, verb, "pass")
        if reopening:
            current = api.rest("GET", ref.path)
    if reopening and current.get("state") != "open":
        message = "GitHub issue read-back failed for reopened state"
        raise RuntimeError(message)
    # Older reopen receipts have one step to verify the issue state and status.
    if step in receipt.pending_steps and receipt.pending_steps != ("reopen_issue",):
        receipt = ledger.advance(receipt, step, ref.issue_id)
    if reopening:
        native_status.apply_status(
            api,
            ref,
            cast("str", current["node_id"]),
            native_status.plan_status(api, ref, "Backlog"),
            ("Backlog", "tbhbdev"),
        )
        receipt = ledger.advance(receipt, receipt.pending_steps[0], ref.issue_id)
    elif native_status.STEP in receipt.pending_steps:
        close_status.set_closed_done(api, ref)
        receipt = ledger.advance(receipt, native_status.STEP, ref.issue_id)
    return current, receipt


def _journaled_patch(ref: client.IssueRef, args: argparse.Namespace) -> JSON:
    verb = cast("str", args.verb)
    is_reopen = verb == "reopen"
    step = "reopen_issue" if is_reopen else "update_issue"
    closing = not is_reopen and args.state == "closed"
    steps = (step, native_status.STEP) if closing or is_reopen else (step,)
    inputs: JSON = {"if_version": args.if_version}
    if not is_reopen:
        issue_title.refuse_vale(getattr(args, "title", None))
        inputs.update({"title": args.title, "state": args.state})
    api, ledger = GitHubClient(), journal.IssueJournal()
    current: JSON = {}
    payload: dict[str, str] = {}

    def validate(_pending: object) -> None:
        current.update(api.rest("GET", ref.path))
        if ledger.receipt(args.request_id) is None:
            payload.update(_validate_patch(api, ref, args, current))
        else:
            api.configure(f"{ref.owner}/{ref.repo}", projects=closing or is_reopen)

    with (
        ledger.request(args.request_id, release_rejected=True),
        journal.write_request((ref,), step, inputs, steps, validate) as state,
    ):
        typed = cast("tuple[journal.IssueJournal, journal.IssueReceipt]", state)
        cur, receipt = _apply_patch_steps(
            api, ref, step, typed, (verb, current, payload or _fields(args, None))
        )
    return {"dry_run": False, "issue": cur, "receipt": asdict(receipt)}


def _with_receipt(result: JSON | None, request_id: str | None) -> JSON | None:
    if request_id and (receipt := journal.IssueJournal().receipt(request_id)):
        return {**(result or {}), "receipt": asdict(receipt)}
    return result


def _run_write(args: argparse.Namespace) -> str:
    if (ref := read.resolve_ref(args.id, getattr(args, "repo", None))) is None:
        msg = "GitHub writes require owner/repo#N"
        raise _UsageError(msg)
    if args.verb == "comment":
        args.request_id = args.request_id or uuid4().hex
        original = (args.original_author, args.original_time)
        request = (args.request_id, args.if_version)
        note = content.WorkNote(args.body, args.kind, args.corrects, original, request)
        result = content.add_comment(ref, note, dry_run=args.dry_run)
        return json.dumps(
            _with_receipt(result, None if args.dry_run else args.request_id)
        )
    if args.verb == "transition":
        args.request_id = None if args.dry_run else args.request_id or uuid4().hex
        opts = content.TransitionContext(
            request=(args.request_id, args.if_version), dry_run=args.dry_run
        )
        result = content.move_issue(ref, args.status, args.reason, ctx=opts)
        return json.dumps(_with_receipt(result, args.request_id))
    if args.verb in {"reopen", "update"} and not args.dry_run:
        args.request_id = args.request_id or uuid4().hex
        return json.dumps(_journaled_patch(ref, args))
    issue_title.refuse_vale(getattr(args, "title", None))
    api = GitHubClient()
    current = api.rest("GET", ref.path)
    payload = _validate_patch(api, ref, args, current)
    return json.dumps({"dry_run": True, "issue": current | payload})


def _store_path() -> Path:
    store = userconfig.load_issue().store
    if store is None:
        msg = "set TBHBDEV_ISSUE_STORE to the issue snapshot file"
        raise _UsageError(msg)
    return Path(store)


def _check_version(args: argparse.Namespace, version: object) -> None:
    if args.if_version is not None and version != args.if_version:
        msg = f"version mismatch: expected {args.if_version}, got {version}"
        raise content.Refused(msg)


def _fields(args: argparse.Namespace, state: object) -> dict[str, str]:
    if args.verb == "reopen":
        if state == "open":
            msg = f"issue {args.id} is already open"
            raise content.Refused(msg)
        return {"state": "open"}
    return {
        key: value for key in ("title", "state") if (value := getattr(args, key, None))
    }


def _run_new(argv: list[str], prog: str) -> int:
    args = argparse.Namespace()
    try:
        parser = _build_new_parser(prog)
        args = parser.parse_args(argv)
        if args.verb == "update" and args.title is None and args.state is None:
            parser.error("update needs --title or --state")
        if (status := issue_transfer.run_if_requested(args)) is not None:
            return status
        output = getattr(args, "handler", _run_write)(args)
    except (_UsageError, ArgumentTypeError, content.Refused, ConfigError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1 if isinstance(exc, content.Refused) else 64
    except (
        GHCommandError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        SubprocessError,
    ) as exc:
        request = getattr(args, "request_id", None)
        suffix = f" (request ID {request})" if request else ""
        if isinstance(exc, GHCommandError):
            reason = f"GitHub is unreachable or refused the request: {exc}"
            print(f"{prog}: {reason}{suffix}", file=sys.stderr)
            print(exc.stderr, end="", file=sys.stderr)
        else:
            print(f"{prog}: {exc}{suffix}", file=sys.stderr)
        return 2
    print(output)
    return 0


def _run_staged(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(
        prog=prog, description="Work with issue drafts and issues."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    lint = commands.add_parser("lint", help="Lint a draft or an issue.")
    lint.add_argument("source", help="A draft file, - for stdin, or owner/repo#N.")
    lint.add_argument("--type", choices=sorted(content_vet.WORK_VARIANTS))
    lint.add_argument("--schemas", type=Path, default=content_vet.SCHEMAS)
    check = commands.add_parser("check", help="Check a live GitHub issue.")
    check.add_argument("source", help="owner/repo#N.")
    for flag in ("--json", "--set-readiness", "--comment", "--skip-other-types"):
        check.add_argument(flag, action="store_true")
    check.add_argument("--schemas", type=Path, default=content_vet.SCHEMAS)
    relations_audit = commands.add_parser(
        "relations-audit", help="Audit issue relations on a snapshot."
    )
    relations_audit.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.command == "relations-audit":
        return relations.audit(args.file, prog)
    if args.command == "lint":
        return _lint(args, prog)
    return _run_check(args, prog)


def _run_check(args: argparse.Namespace, prog: str) -> int:
    code = None
    if args.skip_other_types:
        code = issue_check.skip_other_type(args.source, prog)
    if code is not None:
        return code
    return issue_check.run(
        args.source,
        json_output=args.json,
        **{k: getattr(args, k) for k in ("schemas", "set_readiness", "comment")},
    )


def _read(source: str) -> tuple[str, str | None, str | None]:
    """Return the text to lint, the filed issue's title and the type it names."""
    if source == "-":
        return sys.stdin.read(), None, None
    if (ref := read.qualified_ref(source)) is None:
        return Path(source).read_text(encoding="utf-8"), None, None
    issue = GitHubClient().rest("GET", ref.path)
    text = str(issue.get("body") or "")
    return text, str(issue["title"]), issue_check.issue_type_name(issue)


def _lint(args: argparse.Namespace, prog: str) -> int:
    try:
        text, title, named = _read(args.source)
    except (OSError, UnicodeError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"{prog}: cannot read the issue text: {exc}", file=sys.stderr)
        return 2
    kind = (args.type or named or "").casefold()
    if kind not in content_vet.WORK_VARIANTS:
        print(f"{prog}: give --type for this source", file=sys.stderr)
        return 2
    schemas: Path = args.schemas
    # A filed issue is checked on its body, as `issue create` and `issue check` do.
    live = args.source != "-" and read.qualified_ref(args.source) is not None
    result = issue_check.lint_draft(
        text, kind, schemas, title=title, check_metadata=not live
    )
    pinned = schemas == content_vet.SCHEMAS
    version = f"version {content_vet.SCHEMA_VERSION}" if pinned else schemas
    print(f"schema: {version}")
    groups = {"error": result.refusals, "warning": result.warnings}
    for severity, findings in groups.items():
        for finding in findings:
            section = content_vet.section(finding)
            print(f"{severity} {finding.code} [{section}] {finding.message}")
    print(f"{len(result.refusals)} errors, {len(result.warnings)} warnings.")
    return 1 if result.refusals else 0


def main(argv: list[str], prog: str) -> int:
    """Dispatch issue commands to their implementations."""
    if argv[:1] in (["-h"], ["--help"]):
        issue_help.run(argv, prog)
    if argv[:1] in (["create"], ["decision"]):
        command = issue_creation if argv[0] == "create" else read_snapshot
        return command.main(argv[1:], prog)
    if argv[:1] in (["edit"], ["refresh"], ["rehearse"]):
        run = {"edit": issue_edit.main, "refresh": read_snapshot.refresh_main}
        return run.get(argv[0], issue_rehearse.main)(argv[1:], prog)
    if argv and argv[0] in issue_help.STAGED:
        return _run_staged(argv, prog)
    if argv and argv[0] in NEW_VERBS | ruling.VERBS:
        return _run_new(argv, prog)
    return close.main(["issue", *argv], prog=prog)
