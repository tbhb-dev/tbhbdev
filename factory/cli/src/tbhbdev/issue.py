"""Issue staging, audit, read, and write commands."""

import argparse
import json
import os
import re
import sqlite3
import subprocess  # nosec B404
import sys
from argparse import ArgumentTypeError
from contextlib import closing, nullcontext
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NoReturn, cast, override
from uuid import uuid4

from tbhbdev import (
    adr_decision,
    content_vet,
    issue_check,
    issue_ids,
    issue_import,
    issue_move_touches,
    issue_record_audit,
    issue_status,
    userconfig,
)
from tbhbdev.content import issue_client, issue_read, issue_relations, issue_transfer
from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import GitHubClient, SubprocessError, visibility
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope
from tbhbdev.content.issues import IssueRef, WorkNote
from tbhbdev.support import locks
from tbhbdev.userconfig import ConfigError
lazy from tbhbdev.pull_request import close, issue_creation

_NOTE = re.compile(r"\A---(\r?\n)(.*?)^---[ \t]*(?=\r?$)", re.MULTILINE | re.DOTALL)

EXIT_STALE = 75

READ_VERBS = frozenset({"list", "show", "search", "precedent"})
NEW_VERBS = READ_VERBS | {"update", "comment", "reopen", "view", "move"}


class _UsageError(Exception):
    """Invalid command-line usage."""


class _StaleNote(content.Refused):
    """The supplied hash doesn't match the vault note."""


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


def _non_negative_int(raw: str) -> int:
    return _int_at_least(raw, 0)


def _cursor(raw: str) -> int | str:
    return raw if raw.startswith("snap:") else _non_negative_int(raw)


def _non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise ArgumentTypeError(msg)
    return raw


def _iso_date(raw: str) -> date:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        msg = f"expected YYYY-MM-DD date, got {raw!r}"
        raise ArgumentTypeError(msg) from exc


def _add_read_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true")
    issue_read.add_freshness_flags(parser)
    parser.add_argument("--limit", type=_positive_int, default=None)
    parser.add_argument("--cursor", type=_cursor, default=0)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--date", type=_iso_date, default=None)


def _add_write_flags(parser: argparse.ArgumentParser) -> None:
    parser.epilog = (
        "Set TBHBDEV_ISSUE_WRITER to vault or github. With vault selected, "
        "TBHBDEV_ISSUE_STORE names the Markdown note directory."
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--request-id", type=_non_blank, default=None)
    parser.add_argument("--if-version", type=_positive_int, default=None)
    parser.add_argument("--if-sha", help="SHA-256 of the vault note's raw bytes.")
    parser.add_argument("--lock-held", action="store_true", help="Caller holds .lock.")


def _build_new_parser(prog: str) -> _Parser:
    parser = _Parser(prog=prog, description="Read and update issues.")
    sub = parser.add_subparsers(dest="verb", required=True)

    listing = sub.add_parser("list", help="List issues.")
    show = sub.add_parser("show", help="Show one issue.")
    show.add_argument("id", type=_non_blank)
    search = sub.add_parser("search", help="Search decisions.")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--repo", action="append", metavar="OWNER/REPO")
    precedent = sub.add_parser("precedent", help="Find precedent decisions.")
    precedent.add_argument("query", nargs="?", default="")
    precedent.add_argument("--scope", action="append", default=[])
    precedent.add_argument("--repo", action="append", metavar="OWNER/REPO")
    for reader in (listing, show, search, precedent):
        _add_read_flags(reader)

    view = sub.add_parser("view", help="View a GitHub issue.")
    view.add_argument("--history", action="store_true")
    view.add_argument("--date", type=_iso_date, default=None)
    issue_transfer.add_flags(sub.add_parser, listing, view, _non_blank)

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
    data = json.loads(path.read_text(encoding="utf-8"))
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


def _load_snapshot_rows(
    repos: list[str] | None,
) -> tuple[list[dict[str, object]], float]:
    db_path = Path(
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3"
    )
    credential = os.environ.get("TBHBDEV_SNAPSHOT_CREDENTIAL") or "default"
    resolved = [r.casefold() for r in (repos or [])]
    if not resolved and db_path.exists():
        with closing(sqlite3.connect(db_path)) as conn:
            meta = conn.execute(
                "SELECT access_set_json FROM snapshot_meta WHERE id = 1"
            ).fetchone()
            if meta is not None:
                resolved = cast("list[str]", json.loads(meta[0]))
    snap = IssueSnapshotStore(
        db_path, SnapshotScope(credential, tuple(resolved))
    ).run_snapshot(offline=True)
    rows = snap.rows["issue"]
    if resolved:
        repo_set = set(resolved)
        rows = [r for r in rows if str(r.get("repo", "")).casefold() in repo_set]
    return rows, snap.age_seconds


def _find_snapshot_item(
    rows: list[dict[str, object]], target: str
) -> dict[str, object]:
    folded = target.casefold()
    for row in rows:
        fid = str(
            cast("dict[str, object]", row.get("fields") or {}).get("ID", "")
        ).casefold()
        if folded in {
            str(row.get("address", "")).casefold(),
            str(row.get("id", "")).casefold(),
            fid,
        }:
            return row
    msg = f"issue {target} not found"
    raise content.Refused(msg)


def _format_decision_line(item: dict[str, object]) -> str:
    ident = item.get("address") or item.get("id")
    if "validity" in item:
        return (
            f"{ident}\t{item['validity']}\t{item['authority']}"
            f"\t{item['actual_duty']}\t{item['title']}"
        )
    return f"{ident}\t{item.get('state')}\t{item.get('title')}"


def _run_decision_snapshot(args: argparse.Namespace) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
    rows, age = _load_snapshot_rows(getattr(args, "repo", None))
    opts = adr_decision.ReadOptions(
        as_of=getattr(args, "date", None),
        index_age=age,
        include_history=bool(getattr(args, "history", False)),
    )
    cursor, limit = getattr(args, "cursor", 0), getattr(args, "limit", None)
    offset = cursor if isinstance(cursor, int) else 0
    end = offset + limit if limit is not None else None
    if args.verb in {"search", "precedent"}:
        matches = (
            adr_decision.search_decisions(rows, args.query, opts)[offset:end]
            if args.verb == "search"
            else adr_decision.find_precedent(
                rows, query=args.query, scope=args.scope, options=opts
            )
        )
        if args.json:
            return json.dumps(
                {
                    "schema_version": 1,
                    "index_age": age,
                    "count": len(matches),
                    "matches": matches,
                }
            )
        return "\n".join(_format_decision_line(m) for m in matches) or "(no matches)"

    visible = {
        str(r.get("address") or r.get("id") or ""): r
        for r in rows
        if r.get("address") or r.get("id")
    }
    enriched = [
        adr_decision.evaluate_decision(r, visible, opts)
        if adr_decision.is_decision_row(r)
        else r
        for r in rows
    ]
    if args.verb in {"show", "view"}:
        item = _find_snapshot_item(
            enriched, args.id if args.verb == "show" else args.ref
        )
        return (
            json.dumps({"schema_version": 1, "index_age": age, "issue": item})
            if args.json
            else _format_decision_line(item)
        )
    page = enriched[offset:end]
    if args.json:
        return json.dumps({"schema_version": 1, "index_age": age, "issues": page})
    return "\n".join(_format_decision_line(row) for row in page) or "(no issues)"


def _run_read(args: argparse.Namespace) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
    if args.verb in {"search", "precedent"} or (
        (args.offline or args.snapshot) and os.environ.get("TBHBDEV_ISSUE_SNAPSHOT")
    ):
        return _run_decision_snapshot(args)
    store = _load_store(_store_path())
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


def _run_github(args: argparse.Namespace, ref: IssueRef) -> str:
    if args.verb == "comment":
        args.request_id = args.request_id or uuid4().hex
        original = (args.original_author, args.original_time)
        request = (args.request_id, args.if_version)
        note = WorkNote(args.body, args.kind, args.corrects, original, request)
        return json.dumps(content.add_comment(ref, note, dry_run=args.dry_run))
    api = GitHubClient()
    current = api.rest("GET", ref.path)
    _check_version(args, current.get("version"))
    payload = _fields(args, current.get("state"))
    if title := payload.get("title"):
        repo = f"{ref.owner}/{ref.repo}"
        content.check_text(api, title, "issue title", visibility(api, repo), repo=repo)
    if payload.get("state") == "closed":
        content.close_issue(ref, "completed", client=api, dry_run=True)
    if args.dry_run:
        return json.dumps({"dry_run": True, "issue": current | payload})
    updated = api.rest("PATCH", ref.path, dict(payload))
    issue_client.audit(ref, args.verb, "pass")
    return json.dumps({"dry_run": False, "issue": updated})


def _run_write(args: argparse.Namespace) -> str:
    writer = userconfig.load_issue().writer
    ref = issue_read.qualified_ref(args.id)
    if writer == "github" or (writer is None and args.verb == "comment" and ref):
        if ref is None or args.if_sha is not None or args.lock_held:
            msg = "GitHub writes require owner/repo#N and accept no vault flags"
            raise _UsageError(msg)
        return _run_github(args, ref)
    if args.verb == "comment" and any(
        (args.kind, args.corrects, args.original_author, args.original_time)
    ):
        msg = "work notes require a live issue reference (owner/repo#N)"
        raise _UsageError(msg)
    if writer == "vault":
        return _run_vault(args, _store_path(".tbhbdev/issues").resolve())
    if args.if_sha is not None or args.lock_held:
        msg = "--if-sha and --lock-held require TBHBDEV_ISSUE_WRITER=vault"
        raise _UsageError(msg)
    return _run_snapshot_write(args)


def _store_path(default: str = ".tbhbdev/issues.json") -> Path:
    return userconfig.load_issue().store or Path(default)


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


def _run_vault(args: argparse.Namespace, vault: Path) -> str:
    filename = args.id if args.id.endswith(".md") else f"{args.id}.md"
    note = (vault / filename).resolve()
    if not note.is_relative_to(vault):
        msg = "the issue note must be inside the vault"
        raise _UsageError(msg)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    with nullcontext() if args.lock_held else locks.locked_path(vault / ".lock", flags):
        raw = note.read_bytes()
        if args.if_sha != sha256(raw).hexdigest():
            msg = "vault note changed or --if-sha was omitted"
            raise _StaleNote(msg)
        edited = _edit_note(args, raw.decode())
        if not args.dry_run:
            with TemporaryDirectory(dir=note.parent) as directory:
                temporary = Path(directory) / note.name
                temporary.write_bytes(edited.encode())
                temporary.chmod(note.stat().st_mode & 0o777)
                temporary.replace(note)
    return json.dumps({"dry_run": args.dry_run, "issue": args.id, "note": edited})


def _edit_note(args: argparse.Namespace, text: str) -> str:
    match = _NOTE.match(text)
    if match is None:
        msg = "the issue note needs YAML frontmatter"
        raise content.Refused(msg)
    newline, header = match.groups()
    values = dict(re.findall(r"""(?m)^["']?([a-z_]+)["']?:[ \t]*([^#\r\n]*)""", header))
    version = int(values.get("version", "0").strip(" \t\"'"))
    _check_version(args, version)
    fields = _fields(args, values.get("state", "open").strip(" \t\"'"))
    fields["version"] = str(version + 1)
    if "title" in fields:
        fields["title"] = json.dumps(fields["title"], ensure_ascii=False)
    if args.request_id is not None:
        fields["last_request_id"] = json.dumps(args.request_id, ensure_ascii=False)
    for key, value in fields.items():
        line = f"{key}: {value}"
        key_pattern = rf"""(?:{key}|"{key}"|'{key}')"""
        pattern = rf"(?m)^{key_pattern}:[^\r\n]*(?:(?:\r?\n)+[ \t]+[^\r\n]*)*"
        header, replaced = re.subn(pattern, lambda _, line=line: line, header)
        if not replaced:
            header += line + newline
    edited = text[: match.start(2)] + header + text[match.end(2) :]
    if args.verb == "comment":
        edited += f"{newline}{newline}## Comment{newline}{newline}{args.body}{newline}"
    return edited


def _run_snapshot_write(args: argparse.Namespace) -> str:
    store_path = _store_path()
    store = _load_store(store_path)
    issues = cast("list[dict[str, object]]", store["issues"])
    index, item = _find_issue(issues, args.id)
    version = item.get("version", 0)
    _check_version(args, version)
    updated = item | _fields(args, item.get("state"))
    if args.verb == "comment":
        comments = cast("list[object]", updated.get("comments", []))
        note = {"body": args.body, "request_id": args.request_id}
        updated["comments"] = [*comments, note]
    updated["version"] = cast("int", version) + 1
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
        use_decision_snap = (
            args.verb in {"view", "list"}
            and (args.offline or args.snapshot)
            and bool(os.environ.get("TBHBDEV_ISSUE_SNAPSHOT"))
            and not isinstance(getattr(args, "cursor", 0), str)
            and (args.verb == "view" or args.limit is None)
        )
        if use_decision_snap:
            output = _run_decision_snapshot(args)
        elif (status := issue_transfer.run_if_requested(args)) is not None:
            return status
        else:
            output = _run_read(args) if args.verb in READ_VERBS else _run_write(args)
    except (_UsageError, ArgumentTypeError, content.Refused, ConfigError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        if isinstance(exc, _StaleNote):
            return EXIT_STALE
        return 1 if isinstance(exc, content.Refused) else 64
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        request = getattr(args, "request_id", None)
        suffix = f" (request ID {request})" if request else ""
        print(f"{prog}: {exc}{suffix}", file=sys.stderr)
        return 2
    print(output)
    return 0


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
    for flag in ("--json", "--set-readiness", "--comment", "--skip-other-types"):
        check.add_argument(flag, action="store_true")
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
    move_touches = commands.add_parser(
        "move-touches",
        help="Move Touches: lines before ## Context to the end of ## Context.",
    )
    move_touches.add_argument(
        "targets", nargs="+", help="owner/repo or owner/repo#N targets."
    )
    move_touches.add_argument("--dry-run", action="store_true")
    record_audit = commands.add_parser(
        "record-audit",
        help="Compare open imported issues against their record blocks.",
    )
    record_audit.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    auditors = {
        "relations-audit": issue_relations.audit,
        "record-audit": issue_record_audit.run,
    }
    if auditor := auditors.get(args.command):
        return auditor(args.file, prog)
    if args.command == "move-touches":
        return issue_move_touches.run(args.targets, dry_run=args.dry_run, prog=prog)
    if args.command == "lint":
        return _lint(args, prog)
    if args.command == "check":
        return _run_check(args, prog)
    if args.command == "ids":
        return issue_ids.run(args.file, prog)
    return _run_import(args.file, prog)


def _run_check(args: argparse.Namespace, prog: str) -> int:
    if args.skip_other_types:
        code = _skip_other_type(args.source, prog)
        if code is not None:
            return code
    return issue_check.run(
        args.source,
        json_output=args.json,
        **{k: getattr(args, k) for k in ("schemas", "set_readiness", "comment")},
    )


def _skip_other_type(source: str, prog: str) -> int | None:
    """Return an exit code when the issue is not a type the check handles."""
    ref = issue_read.qualified_ref(source)
    if ref is None:
        print(f"{prog}: expected owner/repo#N, got {source!r}", file=sys.stderr)
        return 2
    try:
        found = GitHubClient().rest("GET", ref.path)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"{prog}: cannot read the issue type: {exc}", file=sys.stderr)
        return 2
    type_name = issue_check.issue_type_name(found)
    if type_name in issue_check.APP_TYPES:
        return None
    print(f"skipped: {type_name or 'untyped'} issues are not checked")
    return 0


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
    issue = GitHubClient().rest("GET", ref.path)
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
    if argv[:1] == ["create"]:
        return issue_creation.main(argv[1:], prog)
    if argv and argv[0] in {
        "import",
        "ids",
        "lint",
        "check",
        "relations-audit",
        "record-audit",
        "move-touches",
    }:
        return _run_staged(argv, prog)
    if argv and argv[0] in NEW_VERBS:
        return _run_new(argv, prog)
    return close.main(["issue", *argv], prog=prog)
