"""Issue staging, audit, read, and write commands."""

import argparse
import json
import os
import re
import subprocess  # nosec B404
import sys
from pathlib import Path
from typing import NoReturn, cast, override
from uuid import uuid4

from tbhbdev import content_vet, issue_check, issue_ids, issue_import, issue_status
from tbhbdev.content import issue_relations
from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import GhClient, SubprocessError
from tbhbdev.content.issues import IssueRef, WorkNote
lazy from tbhbdev.pull_request import close

_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_WORKFLOW = re.compile(r"[A-Za-z0-9._:-]{1,128}")

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_UNAVAILABLE = 2
EXIT_USAGE = 64

READ_VERBS = frozenset({"list", "show"})
WRITE_VERBS = frozenset({"update", "comment", "reopen", "move", "close"})
NEW_VERBS = READ_VERBS | WRITE_VERBS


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
        raise argparse.ArgumentTypeError(msg)
    return value


def _positive_int(raw: str) -> int:
    return _int_at_least(raw, 1)


def _non_negative_int(raw: str) -> int:
    return _int_at_least(raw, 0)


def _non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise argparse.ArgumentTypeError(msg)
    return raw


def _workflow(raw: str) -> str:
    if not _WORKFLOW.fullmatch(raw):
        msg = "must be 1 to 128 characters of A-Za-z0-9._:-"
        raise argparse.ArgumentTypeError(msg)
    return raw


def _parse_live_ref(raw: str) -> IssueRef | None:
    if match := _REFERENCE.fullmatch(raw):
        return IssueRef(match["owner"], match["repo"], int(match["number"]))
    return None


def _authorize_actor(workflow: str | None) -> str:
    try:
        return close.closer(os.environ, workflow)
    except SystemExit as exc:
        raise content.Refused(str(exc)) from None


def _add_read_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true")
    freshness = parser.add_mutually_exclusive_group()
    freshness.add_argument("--offline", action="store_true")
    freshness.add_argument("--snapshot", action="store_true")
    freshness.add_argument("--fresh", action="store_true")
    parser.add_argument("--limit", type=_positive_int, default=None)
    parser.add_argument("--cursor", type=_non_negative_int, default=0)


def _add_write_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--request-id", type=_non_blank, default=None)
    parser.add_argument("--if-version", type=_positive_int, default=None)


def _build_new_parser(prog: str) -> _Parser:
    parser = _Parser(prog=prog, description="Read and update issues.")
    sub = parser.add_subparsers(dest="verb", required=True)

    listing = sub.add_parser("list", help="List issues.")
    show = sub.add_parser("show", help="Show one issue.")
    show.add_argument("id", type=_non_blank)
    for reader in (listing, show):
        _add_read_flags(reader)

    update = sub.add_parser("update", help="Update an existing issue.")
    update.add_argument("--title", type=_non_blank, default=None)
    update.add_argument("--state", choices=("open", "closed"), default=None)
    comment = sub.add_parser("comment", help="Append a note to owner/repo#N.")
    comment.add_argument("--body", required=True, type=_non_blank)
    comment.add_argument("--kind", choices=content.WORK_NOTE_KINDS)
    comment.add_argument("--corrects", type=_positive_int, metavar="COMMENT_ID")
    comment.add_argument("--original-author", type=_non_blank)
    comment.add_argument("--original-time", type=_non_blank)
    reopen = sub.add_parser("reopen", help="Reopen a closed issue.")
    reopen.add_argument(
        "--status", choices=content.OPEN_WORK_STATUSES, default="Backlog"
    )
    reopen.add_argument("--reason", type=_non_blank, default=None)
    reopen.add_argument("--worker-workflow", type=_workflow, default=None)

    move = sub.add_parser("move", help="Move an open issue's Work status.")
    move.add_argument("--status", choices=content.OPEN_WORK_STATUSES, default=None)
    move.add_argument("--reason", type=_non_blank, default=None)
    move.add_argument("--repo", type=_non_blank, default=None)
    move.add_argument("--worker-workflow", type=_workflow, default=None)

    closing = sub.add_parser("close", help="Close an issue with evidence.")
    closing.add_argument(
        "--reason", required=True, choices=sorted(content.CLOSE_STATE_REASONS)
    )
    closing.add_argument("--comment", type=_non_blank, default=None)
    closing.add_argument(
        "--pr", "--merged-pr", dest="merged_pr", type=_non_blank, default=None
    )
    closing.add_argument("--duplicate-of", type=_non_blank, default=None)
    closing.add_argument("--worker-workflow", type=_workflow, default=None)

    for writer in (update, comment, reopen, move, closing):
        writer.add_argument("id", type=_non_blank)
        _add_write_flags(writer)

    return parser


def _load_store(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        msg = f"cannot read issue store: {exc}"
        raise RuntimeError(msg) from exc
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        msg = "invalid issue store format"
        raise TypeError(msg)
    return cast("dict[str, object]", data)


def _find_issue(
    issues: list[dict[str, object]], issue_id: str
) -> tuple[int, dict[str, object]]:
    for index, item in enumerate(issues):
        if item.get("id") == issue_id:
            return index, item
    msg = f"issue {issue_id} not found"
    raise content.Refused(msg)


def _run_read(args: argparse.Namespace, store_path: Path) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
    store = _load_store(store_path)
    if args.offline and store.get("allow_offline") is False:
        msg = "offline reads are disabled for this store"
        raise content.Refused(msg)
    issues = cast("list[dict[str, object]]", store["issues"])
    if args.verb == "list":
        end = args.cursor + args.limit if args.limit is not None else None
        page = issues[args.cursor : end]
        if args.json:
            return json.dumps({"issues": page})
        rows = (
            f"{row.get('id')}\t{row.get('state')}\t{row.get('title')}" for row in page
        )
        return "\n".join(rows) or "(no issues)"
    _, item = _find_issue(issues, args.id)
    if args.json:
        return json.dumps(item)
    return (
        f"{item.get('id')}: {item.get('title')}"
        f" [{item.get('state')}] (v{item.get('version')})"
    )


def _run_comment(args: argparse.Namespace, store_path: Path) -> str:
    original = (args.original_author, args.original_time)
    if match := _REFERENCE.fullmatch(args.id):
        args.request_id = args.request_id or uuid4().hex
        ref = IssueRef(match["owner"], match["repo"], int(match["number"]))
        request = (args.request_id, args.if_version)
        note = WorkNote(args.body, args.kind, args.corrects, original, request)
        return json.dumps(content.add_comment(ref, note, dry_run=args.dry_run))
    if args.kind or args.corrects or any(original):
        msg = "work notes require a live issue reference (owner/repo#N)"
        raise _UsageError(msg)
    return _run_write(args, store_path)


def _run_write(args: argparse.Namespace, store_path: Path) -> str:
    store = _load_store(store_path)
    issues = cast("list[dict[str, object]]", store["issues"])
    index, item = _find_issue(issues, args.id)
    if args.if_version is not None and item.get("version") != args.if_version:
        msg = f"version mismatch: expected {args.if_version}, got {item.get('version')}"
        raise content.Refused(msg)
    updated = dict(item)
    if args.verb == "update":
        if args.title is not None:
            updated["title"] = args.title
        if args.state is not None:
            updated["state"] = args.state
    elif args.verb == "comment":
        comments = list(cast("list[object]", updated.get("comments", [])))
        comments.append({"body": args.body, "request_id": args.request_id})
        updated["comments"] = comments
    else:
        if updated.get("state") == "open":
            msg = f"issue {args.id} is already open"
            raise content.Refused(msg)
        updated["state"] = "open"
    updated["version"] = cast("int", updated.get("version", 0)) + 1
    if args.request_id is not None:
        updated["last_request_id"] = args.request_id
    if not args.dry_run:
        issues[index] = updated
        store_path.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")
    return json.dumps({"dry_run": args.dry_run, "issue": updated})


def _run_transition(args: argparse.Namespace, store_path: Path) -> str:
    ref = _parse_live_ref(args.id)
    if args.verb == "reopen":
        if ref is None:
            return _run_write(args, store_path)
        actor = _authorize_actor(args.worker_workflow)
        args.request_id = args.request_id or uuid4().hex
        return json.dumps(
            content.reopen_issue(
                ref,
                status=args.status,
                reason=args.reason,
                actor=actor,
                request=(args.request_id, args.if_version),
                dry_run=args.dry_run,
            )
        )
    if ref is None:
        msg = f"{args.verb} requires a live issue reference (owner/repo#N)"
        raise _UsageError(msg)
    if args.verb == "move":
        if args.repo is not None and args.status is not None:
            msg = "cannot move status and repository in the same command"
            raise content.Refused(msg)
        if args.repo is not None:
            msg = "repository move is not supported"
            raise content.Refused(msg)
        if args.status is None:
            msg = "move needs --status"
            raise _UsageError(msg)
        if args.reason is None:
            msg = "move with --status requires --reason"
            raise _UsageError(msg)
        actor = _authorize_actor(args.worker_workflow)
        args.request_id = args.request_id or uuid4().hex
        return json.dumps(
            content.move_issue(
                ref,
                args.status,
                args.reason,
                actor=actor,
                request=(args.request_id, args.if_version),
                dry_run=args.dry_run,
            )
        )
    actor = _authorize_actor(args.worker_workflow)
    args.request_id = args.request_id or uuid4().hex
    return json.dumps(
        content.transition_close_issue(
            ref,
            args.reason,
            comment=args.comment,
            merged_pr=args.merged_pr,
            duplicate_of=args.duplicate_of,
            actor=actor,
            request=(args.request_id, args.if_version),
            dry_run=args.dry_run,
        )
    )


def _run_new(argv: list[str], prog: str) -> int:
    args = argparse.Namespace()
    try:
        parser = _build_new_parser(prog)
        args = parser.parse_args(argv)
        if args.verb == "update" and args.title is None and args.state is None:
            parser.error("update needs --title or --state")
        store_path = Path(os.environ.get("TBHBDEV_ISSUE_STORE", ".tbhbdev/issues.json"))
        if args.verb in READ_VERBS:
            output = _run_read(args, store_path)
        elif args.verb == "comment":
            output = _run_comment(args, store_path)
        elif args.verb in {"reopen", "move", "close"}:
            output = _run_transition(args, store_path)
        else:
            output = _run_write(args, store_path)
    except (_UsageError, content.Refused) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_USAGE if isinstance(exc, _UsageError) else EXIT_REFUSED
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        request = getattr(args, "request_id", None)
        suffix = f" (request ID {request})" if request else ""
        print(f"{prog}: {exc}{suffix}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    print(output)
    return EXIT_OK


def _run_staged(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(
        prog=prog, description="Work with issue drafts, issues, and IDs."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    lint = commands.add_parser("lint", help="Lint a draft or an issue.")
    lint.add_argument(
        "source", help="A draft file, - for standard input, or owner/repo#N."
    )
    lint.add_argument("--type", choices=sorted(content_vet.WORK_VARIANTS))
    lint.add_argument("--schemas", type=Path, default=content_vet.SCHEMAS)
    check = commands.add_parser("check", help="Check a live GitHub issue.")
    check.add_argument("source", help="owner/repo#N.")
    check.add_argument("--json", action="store_true")
    check.add_argument("--set-readiness", action="store_true")
    check.add_argument("--schemas", type=Path, default=content_vet.SCHEMAS)
    stage = commands.add_parser("import", help="Check staged issue blocks.")
    stage.add_argument("file", type=Path)
    stage.add_argument("--check", action="store_true", required=True)
    ids = commands.add_parser("ids", help="Audit the shared ID namespace.")
    ids_subcommands = ids.add_subparsers(required=True)
    audit = ids_subcommands.add_parser(
        "check",
        help="Report IDs and resolve aliases without writing anything.",
        description="Audit a JSON inventory of all issues, decisions, and memories.",
    )
    audit.add_argument(
        "file",
        type=Path,
        help="Inventory with entries (name, id, aliases) and an optional id_map.",
    )
    relations = commands.add_parser(
        "relations-audit", help="Audit issue relations on a snapshot."
    )
    relations.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.command == "relations-audit":
        return issue_relations.audit(args.file, prog)
    if args.command == "lint":
        return _lint(args, prog)
    if args.command == "check":
        return issue_check.run(
            args.source,
            json_output=args.json,
            schemas=args.schemas,
            set_readiness=args.set_readiness,
        )
    if args.command == "ids":
        try:
            inventory = issue_ids.object_(
                json.loads(args.file.read_text(encoding="utf-8")), "inventory"
            )
            entries = issue_ids.array(inventory.get("entries"), "entries")
            return issue_ids.check_ids(
                [issue_ids.object_(entry, "entry") for entry in entries],
                issue_ids.object_(inventory.get("id_map", {}), "id_map"),
            )
        except (OSError, TypeError, ValueError) as exc:
            print(f"{prog}: cannot read ID inventory: {exc}", file=sys.stderr)
            return 2
    return _run_import(args.file, prog)


def _run_import(file: Path, prog: str) -> int:
    try:
        blocks, findings = issue_import.read(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        print(f"{prog}: cannot read issue blocks: {exc}", file=sys.stderr)
        return 2
    findings.extend(issue_import.check(blocks))
    notes = [b.legacy for b in blocks.values() if b.legacy]
    report: dict[str, object] = {}
    if notes and not findings:
        try:
            report = issue_status.report(len(blocks), notes)
        except issue_status.UnmappedStatusError as exc:
            findings.append(issue_import.Finding(exc.note_id, str(exc)))
    for finding in findings:
        print(f"Refused {finding}", file=sys.stderr)
    for block in blocks.values():
        if issue_import.title_warning(block):
            print(f"Warning {block.id}: title shape", file=sys.stderr)
    if findings:
        return 1
    if report:
        print(json.dumps(report, indent=2))
    else:
        print(f"Checked {len(blocks)} issue blocks.")
    return 0


def _read(source: str) -> tuple[str, str | None]:
    """Return the text to lint and the type the source names, if any."""
    if source == "-":
        return sys.stdin.read(), None
    match = _REFERENCE.fullmatch(source)
    if match is None:
        return Path(source).read_text(encoding="utf-8"), None
    ref = IssueRef(match["owner"], match["repo"], int(match["number"]))
    issue = GhClient().rest("GET", ref.path)
    text = f"# {issue['title']}\n\n{issue.get('body') or ''}"
    return text, issue_check.issue_type_name(issue)


def _lint(args: argparse.Namespace, prog: str) -> int:
    try:
        text, named = _read(args.source)
    except (OSError, UnicodeError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"{prog}: cannot read the issue text: {exc}", file=sys.stderr)
        return 2
    kind = (args.type or named or "").casefold()
    if kind not in content_vet.WORK_VARIANTS:
        print(f"{prog}: give --type for this source", file=sys.stderr)
        return 2
    schemas: Path = args.schemas
    result = issue_check.lint_draft(text, kind, schemas)
    pinned = schemas == content_vet.SCHEMAS
    version = f"version {content_vet.SCHEMA_VERSION}" if pinned else schemas
    print(f"schema: {version}")
    for severity, findings in (
        ("error", result.refusals),
        ("warning", result.warnings),
    ):
        for finding in findings:
            section = content_vet.section(finding)
            print(f"{severity} {finding.code} [{section}] {finding.message}")
    print(f"{len(result.refusals)} errors, {len(result.warnings)} warnings.")
    return 1 if result.refusals else 0


def main(argv: list[str], prog: str) -> int:
    """Dispatch issue commands to their implementations."""
    verb = argv[:1]
    if verb in (["import"], ["ids"], ["lint"], ["check"], ["relations-audit"]):
        return _run_staged(argv, prog)
    if verb == ["close"] and not any(_REFERENCE.fullmatch(arg) for arg in argv[1:]):
        return close.main(["issue", *argv], prog=prog)
    if verb and verb[0] in NEW_VERBS:
        return _run_new(argv, prog)
    return close.main(["issue", *argv], prog=prog)
