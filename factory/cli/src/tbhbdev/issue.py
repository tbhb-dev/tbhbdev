"""Issue staging, audit, read, and write commands."""

import argparse
import json
import os
import re
import subprocess  # nosec B404
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast, override
from uuid import uuid4

from markdown_it import MarkdownIt

from tbhbdev import content_vet, issue_check, issue_ids, issue_import, issue_status
from tbhbdev.content import issue_journal, issue_relations
from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import GhClient, SubprocessError
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issue_edit import IssueEdit, edit_issue
from tbhbdev.content.issues import IssueRef, WorkNote
from tbhbdev.content_model import Json, render_issue_body, split_issue_record
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Sequence

_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_REPO = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)")
_USER_CONTENT_EDITS = """query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    issue(number: $number) {
      userContentEdits(first: 100) {
        nodes {
          editor {
            login
            __typename
          }
        }
      }
    }
  }
}"""

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_UNAVAILABLE = 2
EXIT_USAGE = 64

READ_VERBS = frozenset({"list", "show"})
WRITE_VERBS = frozenset({"update", "comment", "reopen"})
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


def _run_new(argv: list[str], prog: str) -> int:
    args = argparse.Namespace()
    try:
        parser = _build_new_parser(prog)
        args = parser.parse_args(argv)
        if args.verb == "update" and args.title is None and args.state is None:
            parser.error("update needs --title or --state")
        store_path = Path(os.environ.get("TBHBDEV_ISSUE_STORE", ".tbhbdev/issues.json"))
        write = _run_comment if args.verb == "comment" else _run_write
        run = _run_read if args.verb in READ_VERBS else write
        output = run(args, store_path)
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
    move_touches = commands.add_parser(
        "move-touches",
        help="Move Touches: lines before ## Context to the end of ## Context.",
    )
    move_touches.add_argument(
        "targets", nargs="+", help="owner/repo or owner/repo#N targets."
    )
    move_touches.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "relations-audit":
        return issue_relations.audit(args.file, prog)
    if args.command == "move-touches":
        return _run_move_touches(args, prog)
    if args.command == "lint":
        return _lint(args, prog)
    if args.command == "check":
        return issue_check.run(
            args.source,
            json_output=args.json,
            schemas=args.schemas,
            set_readiness=args.set_readiness,
        )
    return (
        _run_ids_check(args.file, prog)
        if args.command == "ids"
        else _run_import(args.file, prog)
    )


def _run_ids_check(file: Path, prog: str) -> int:
    try:
        inventory = issue_ids.object_(
            json.loads(file.read_text(encoding="utf-8")), "inventory"
        )
        entries = issue_ids.array(inventory.get("entries"), "entries")
        return issue_ids.check_ids(
            [issue_ids.object_(entry, "entry") for entry in entries],
            issue_ids.object_(inventory.get("id_map", {}), "id_map"),
        )
    except (OSError, TypeError, ValueError) as exc:
        print(f"{prog}: cannot read ID inventory: {exc}", file=sys.stderr)
        return 2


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


def _parse_prose_structure(prose: str) -> tuple[set[int], list[tuple[int, str]]]:
    tokens = MarkdownIt("commonmark").parse(prose)
    fenced: set[int] = set()
    headings: list[tuple[int, str]] = []
    for index, token in enumerate(tokens):
        if token.type in ("fence", "code_block") and token.map is not None:
            fenced.update(range(token.map[0], token.map[1]))
        elif (token.type, token.markup, token.level) == ("heading_open", "##", 0):
            line_idx = cast("list[int]", token.map)[0]
            headings.append((line_idx, tokens[index + 1].content.strip()))
    return fenced, headings


def _delete_line_and_gap(lines: list[str], index: int) -> int:
    del lines[index]
    removed = 1
    if (
        index < len(lines)
        and lines[index] == ""
        and (index == 0 or lines[index - 1] == "")
    ):
        del lines[index]
        removed += 1
    elif (
        index > 0
        and lines[index - 1] == ""
        and (index == len(lines) or lines[index] == "")
    ):
        del lines[index - 1]
        removed += 1
    return removed


def _move_touches_body(body: str) -> tuple[str, dict[str, str] | None]:
    """Move a Touches: line before ## Context to the last line of ## Context."""
    prose, record = split_issue_record(body)
    lines = prose.splitlines()
    fenced, headings = _parse_prose_structure(prose)
    ctx_pos = next(
        (i for i, (_, name) in enumerate(headings) if name.casefold() == "context"),
        None,
    )
    if ctx_pos is None:
        return body, None
    ctx_start = headings[ctx_pos][0]
    ctx_end = headings[ctx_pos + 1][0] if ctx_pos + 1 < len(headings) else len(lines)
    touches_idx = next(
        (
            i
            for i in range(ctx_start)
            if i not in fenced and lines[i].startswith("Touches:")
        ),
        None,
    )
    if touches_idx is None:
        return body, None
    prev_pos = next(
        (i for i in range(ctx_pos - 1, -1, -1) if headings[i][0] < touches_idx), None
    )
    touches_line = lines[touches_idx]
    removed = _delete_line_and_gap(lines, touches_idx)
    ctx_start -= removed
    ctx_end -= removed
    content_end = ctx_end
    while content_end > ctx_start + 1 and lines[content_end - 1] == "":
        content_end -= 1
    tail = [touches_line, *([""] if ctx_end < len(lines) else [])]
    lines[content_end:ctx_end] = ["", *tail]
    new_prose = "\n".join(lines).rstrip("\r\n") + ("\n" if prose.endswith("\n") else "")
    new_body = render_issue_body(new_prose, record) if record is not None else new_prose
    if prev_pos is None:
        return new_body, None
    prev_start, prev_name = headings[prev_pos]
    prev_end = headings[prev_pos + 1][0] - removed
    new_ctx_end = ctx_end - (ctx_end - content_end) + 1 + len(tail)
    sections = {
        prev_name: "\n".join(lines[prev_start + 1 : prev_end]).strip("\n"),
        headings[ctx_pos][1]: "\n".join(lines[ctx_start + 1 : new_ctx_end]).strip("\n"),
    }
    return new_body, sections


def _human_editors(api: GhClient, ref: IssueRef) -> list[str]:
    response = api.graphql(
        _USER_CONTENT_EDITS,
        {"owner": ref.owner, "repo": ref.repo, "number": ref.number},
    )
    data = cast("dict[str, object]", response.get("data") or {})
    repo_data = cast("dict[str, object]", data.get("repository") or {})
    issue_data = cast("dict[str, object]", repo_data.get("issue") or {})
    edits = cast("dict[str, object]", issue_data.get("userContentEdits") or {})
    nodes = cast("list[object]", edits.get("nodes") or [])
    editors: list[str] = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        editor = node.get("editor")
        if not isinstance(editor, dict):
            login = "unknown"
        elif editor.get("__typename") == "Bot" or str(
            editor.get("login") or ""
        ).endswith("[bot]"):
            continue
        else:
            login = str(editor.get("login") or "unknown")
        if login not in editors:
            editors.append(login)
    return editors


def _resolve_targets(api: GhClient, targets: list[str]) -> list[IssueRef]:
    refs: list[IssueRef] = []
    for target in targets:
        if match := _REFERENCE.fullmatch(target):
            refs.append(IssueRef(match["owner"], match["repo"], int(match["number"])))
            continue
        if match := _REPO.fullmatch(target):
            owner, repo = match["owner"], match["repo"]
            page = 1
            while True:
                raw: object = api.rest(
                    "GET",
                    f"/repos/{owner}/{repo}/issues?state=open&per_page=100&page={page}",
                )
                if not isinstance(raw, list) or not raw:
                    break
                items = cast("list[dict[str, object]]", raw)
                refs.extend(
                    IssueRef(owner, repo, cast("int", item["number"]))
                    for item in items
                    if "pull_request" not in item
                )
                page += 1
            continue
        msg = f"invalid target {target!r}; expected owner/repo or owner/repo#N"
        raise _UsageError(msg)
    return refs


def _patch_preamble_body(
    api: GhClient, ref: IssueRef, current: Json, new_body: str, *, dry_run: bool
) -> None:
    repo = f"{ref.owner}/{ref.repo}"

    def validate(_pending: Sequence[str]) -> None:
        content.check_text(
            api, new_body, "issue body", _visibility(api, repo), repo=repo
        )

    if dry_run:
        validate(("edit_issue",))
        return
    payload: Json = {"body": new_body}
    with issue_journal.write_request(
        (ref,), "edit_issue", payload, ("edit_issue",), validate
    ) as st:
        journal, receipt = st or (None, None)
        if receipt is not None and not receipt.pending_steps:
            return
        latest = api.rest("GET", ref.path)
        rev_keys = ("version", "updated_at", "body")
        if tuple(latest.get(k) for k in rev_keys) != tuple(
            current.get(k) for k in rev_keys
        ):
            msg = f"stale revision for {ref.issue_id}: issue changed before write"
            raise issue_journal.JournalConflict(msg)
        api.rest("PATCH", ref.path, payload)
        _audit(ref, "edit_issue", "pass", caller="tbhbdev issue")
        if journal is not None and receipt is not None:
            journal.advance(receipt, "edit_issue", ref.issue_id)


def _apply_move_touches(api: GhClient, ref: IssueRef, *, dry_run: bool) -> str:
    current = api.rest("GET", ref.path)
    if editors := _human_editors(api, ref):
        return f"Skipped {ref.issue_id}: edited by {', '.join(editors)}"
    raw_body = str(current.get("body") or "")
    new_body, sections = _move_touches_body(raw_body)
    if new_body == raw_body:
        return f"Unchanged {ref.issue_id}"
    if sections is not None:
        edit_issue(
            ref,
            IssueEdit(sections=sections),
            client=api,
            caller="tbhbdev issue",
            dry_run=dry_run,
        )
    else:
        _patch_preamble_body(api, ref, current, new_body, dry_run=dry_run)
    return f"Would update {ref.issue_id}" if dry_run else f"Updated {ref.issue_id}"


def _run_move_touches(args: argparse.Namespace, prog: str) -> int:
    api = GhClient()
    try:
        refs = _resolve_targets(api, args.targets)
        for ref in refs:
            print(_apply_move_touches(api, ref, dry_run=args.dry_run))
    except _UsageError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (content.Refused, issue_journal.JournalConflict) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    return EXIT_OK


def main(argv: list[str], prog: str) -> int:
    """Dispatch issue commands to their implementations."""
    verb = argv[:1]
    if verb in (
        ["import"],
        ["ids"],
        ["lint"],
        ["check"],
        ["relations-audit"],
        ["move-touches"],
    ):
        return _run_staged(argv, prog)
    if verb and verb[0] in NEW_VERBS:
        return _run_new(argv, prog)
    return close.main(["issue", *argv], prog=prog)
