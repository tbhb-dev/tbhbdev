"""Issue staging, audit, read, and write commands."""

import argparse
import hashlib
import hmac
import io
import json
import os
import re
import sqlite3
import subprocess  # nosec B404
import sys
import time
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import NoReturn, cast, override
from uuid import uuid4

from tbhbdev import content_vet, issue_check, issue_ids, issue_import, issue_status
from tbhbdev.content import issue_read, issue_relations
from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import GhClient, SubprocessError
from tbhbdev.content.issues import WorkNote
lazy from tbhbdev.content_model import Json
lazy from tbhbdev.pull_request import close

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_UNAVAILABLE = 2
EXIT_USAGE = 64

READ_VERBS = frozenset({"list", "show"})
NEW_VERBS = READ_VERBS | {"update", "comment", "reopen", "view"}

_PIN_CURSOR = re.compile(r"pin\.([0-9]+)\.([0-9]+)\.([0-9a-f]{24})")
_UNQUERIED = frozenset(
    {"verb", "json", "offline", "snapshot", "fresh", "limit", "cursor", "include"}
)
_KEPT_SNAPSHOTS = 5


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


def _page_cursor(raw: str) -> int | str:
    return raw if _PIN_CURSOR.fullmatch(raw) else _non_negative_int(raw)


def _add_read_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true")
    freshness = parser.add_mutually_exclusive_group()
    freshness.add_argument("--offline", action="store_true")
    freshness.add_argument("--snapshot", action="store_true")
    freshness.add_argument("--fresh", action="store_true")
    parser.add_argument("--limit", type=_positive_int, default=None)
    parser.add_argument("--cursor", type=_page_cursor, default=0)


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
    issue_read.add_list_flags(listing, _non_blank)

    view = sub.add_parser("view", help="View a GitHub issue.")
    issue_read.add_view_flags(view, _non_blank)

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
    for writer in (update, comment, reopen):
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


def _principal() -> str:
    done = close.gh(["auth", "token"])
    token = done.stdout.strip()
    if done.returncode or not token:
        msg = "no usable GitHub credential; cached snapshots are not readable"
        raise content.Refused(msg)
    return hashlib.sha256(token.encode()).hexdigest()


def _pin_cursor(principal: str, query: str, snapshot: int, offset: int) -> str:
    bound = "\0".join((principal, query, str(snapshot), str(offset)))
    return f"pin.{snapshot}.{offset}.{hashlib.sha256(bound.encode()).hexdigest()[:24]}"


def _bootstrap(
    db: sqlite3.Connection, args: argparse.Namespace, principal: str, query: str
) -> tuple[int, float, list[dict[str, object]]]:
    """Read every issue with all sections and publish it only when complete."""
    live = argparse.Namespace(**vars(args))
    live.json, live.fresh, live.offline, live.snapshot = True, True, False, False
    live.include, live.cursor, live.limit = list(issue_read.SECTIONS), 0, None
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        issue_read.run_if_requested(live)
    result: Json = json.loads(out.getvalue())
    rows = cast("list[dict[str, object]]", result["issues"])
    if not result["complete"]:
        if not rows:
            with db:
                db.execute(
                    "DELETE FROM snapshots WHERE principal = ? AND query = ?",
                    (principal, query),
                )
        problems = cast("list[str]", result["problems"])
        msg = "snapshot not published, read incomplete: " + "; ".join(problems)
        raise RuntimeError(msg)
    created = time.time()
    with db:
        done = db.execute(
            "INSERT INTO snapshots (principal, query, created, rows)"
            " VALUES (?, ?, ?, ?)",
            (principal, query, created, json.dumps(rows)),
        )
        db.execute(
            "DELETE FROM snapshots WHERE principal = ? AND query = ? AND id <= ?",
            (principal, query, (done.lastrowid or 0) - _KEPT_SNAPSHOTS),
        )
    return done.lastrowid or 0, created, rows


def _pinned(args: argparse.Namespace) -> bool:
    return bool(args.offline or args.snapshot or args.fresh) or isinstance(
        args.cursor, str
    )


def _run_pinned(args: argparse.Namespace) -> str:
    """Page one complete snapshot bound to the reader, the query, and the cursor."""
    principal = _principal()
    flags = {k: v for k, v in vars(args).items() if k not in _UNQUERIED}
    flags["repo"] = sorted({repo.casefold() for repo in args.repo})
    query = json.dumps(flags, sort_keys=True)
    path = Path(os.environ.get("TBHBDEV_ISSUE_SNAPSHOTS", ".tbhbdev/pins.sqlite"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY"
            " AUTOINCREMENT, principal TEXT, query TEXT, created REAL, rows TEXT)"
        )
        select = (
            "SELECT id, created, rows FROM snapshots WHERE principal = ? AND query = ?"
        )
        parameters: tuple[object, ...] = (principal, query)
        offset = 0
        if isinstance(args.cursor, str):
            _, snapshot, raw, _ = args.cursor.split(".")
            offset = int(raw)
            expected = _pin_cursor(principal, query, int(snapshot), offset)
            if not hmac.compare_digest(args.cursor, expected):
                msg = "cursor does not belong to this reader, query, and snapshot"
                raise content.Refused(msg)
            select, parameters = select + " AND id = ?", (*parameters, int(snapshot))
        elif args.cursor:
            msg = "continue a pinned read with the cursor of its previous page"
            raise content.Refused(msg)
        pinned = isinstance(args.cursor, str)
        found = None
        if pinned or not args.fresh:
            found = db.execute(
                select + " ORDER BY id DESC LIMIT 1", parameters
            ).fetchone()
        if found is None and (pinned or args.offline):
            msg = "no complete snapshot for this query; read it fresh first"
            raise content.Refused(msg)
        if found is None:
            snapshot, created, rows = _bootstrap(db, args, principal, query)
        else:
            snapshot, created, text = found
            rows = json.loads(text)
    drop = set(issue_read.SECTIONS) - set(args.include or [])
    end = offset + args.limit if args.limit is not None else len(rows)
    page = [{k: v for k, v in row.items() if k not in drop} for row in rows[offset:end]]
    info = {"id": snapshot, "age_seconds": max(0, int(time.time() - created))}
    cursor = _pin_cursor(principal, query, snapshot, end) if end < len(rows) else None
    if args.json:
        result = {"schema_version": 1, "complete": True, "snapshot": info}
        return json.dumps(result | {"issues": page, "next_cursor": cursor})
    lines = [
        f"{r['id'] or '-'}\t{r['address']}\t{r['state']}\t{r['title']}" for r in page
    ]
    footer = f"snapshot {snapshot}, age {info['age_seconds']}s, next {cursor}"
    return "\n".join([*lines, footer])


def _run_comment(args: argparse.Namespace, store_path: Path) -> str:
    original = (args.original_author, args.original_time)
    if (ref := issue_read.qualified_ref(args.id)) is not None:
        args.request_id = args.request_id or uuid4().hex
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


def _run_new(argv: list[str], prog: str) -> int:
    args = argparse.Namespace()
    try:
        parser = _build_new_parser(prog)
        args = parser.parse_args(argv)
        if args.verb == "update" and args.title is None and args.state is None:
            parser.error("update needs --title or --state")
        if args.verb == "list" and args.repo and _pinned(args):
            print(_run_pinned(args))
            return EXIT_OK
        if (status := issue_read.run_if_requested(args)) is not None:
            return status
        store_path = Path(os.environ.get("TBHBDEV_ISSUE_STORE", ".tbhbdev/issues.json"))
        write = _run_comment if args.verb == "comment" else _run_write
        run = _run_read if args.verb in READ_VERBS else write
        output = run(args, store_path)
    except (_UsageError, argparse.ArgumentTypeError, content.Refused) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_REFUSED if isinstance(exc, content.Refused) else EXIT_USAGE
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
    if (ref := issue_read.qualified_ref(source)) is None:
        return Path(source).read_text(encoding="utf-8"), None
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
    if verb and verb[0] in NEW_VERBS:
        return _run_new(argv, prog)
    return close.main(["issue", *argv], prog=prog)
