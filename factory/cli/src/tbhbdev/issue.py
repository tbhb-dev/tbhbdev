"""Issue staging, audit, read, and write commands."""

import argparse
import json
import os
import re
import subprocess  # nosec B404
import sys
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast, override
from uuid import UUID

from tbhbdev import content_vet, issue_check, issue_import, issue_status
from tbhbdev.content import issue_relations
from tbhbdev.content import issues as github_issues
from tbhbdev.content.issue_client import GhClient
from tbhbdev.content.issues import IssueRef
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Iterable

_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_UNAVAILABLE = 2
EXIT_USAGE = 64

READ_VERBS = frozenset({"list", "show", "view"})
WRITE_VERBS = frozenset({"update", "comment", "reopen"})
NEW_VERBS = READ_VERBS | WRITE_VERBS


class _UsageError(Exception):
    """Invalid command-line usage."""


class _RefusalError(Exception):
    """Operation refused by policy or state."""


class _UnavailableError(Exception):
    """Required input or source is unavailable."""


class _Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _int_at_least(raw: str, minimum: int) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        msg = f"expected integer, got {raw!r}"
        raise argparse.ArgumentTypeError(msg) from exc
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


def _add_github_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO")
    parser.add_argument("--include", action="append", choices=github_issues.SECTIONS)


def _add_write_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--request-id", type=_non_blank, default=None)
    parser.add_argument("--if-version", type=_positive_int, default=None)


def _build_new_parser(prog: str) -> _Parser:
    parser = _Parser(prog=prog, description="Read and update issues.")
    sub = parser.add_subparsers(dest="verb", required=True)

    list_parser = sub.add_parser("list", help="List issues.")
    _add_read_flags(list_parser)
    _add_github_flags(list_parser)
    for name in github_issues.FILTERS:
        list_parser.add_argument(f"--{name}", type=_non_blank)

    view_parser = sub.add_parser("view", help="View a GitHub issue.")
    view_parser.add_argument("ref", type=_non_blank)
    view_parser.add_argument("--json", action="store_true")
    _add_github_flags(view_parser)

    show_parser = sub.add_parser("show", help="Show one issue.")
    show_parser.add_argument("id", type=_non_blank)
    _add_read_flags(show_parser)

    update_parser = sub.add_parser("update", help="Update an existing issue.")
    update_parser.add_argument("id", type=_non_blank)
    update_parser.add_argument("--title", type=_non_blank, default=None)
    update_parser.add_argument("--state", choices=("open", "closed"), default=None)
    _add_write_flags(update_parser)

    comment_parser = sub.add_parser("comment", help="Comment on an existing issue.")
    comment_parser.add_argument("id", type=_non_blank)
    comment_parser.add_argument("--body", required=True, type=_non_blank)
    _add_write_flags(comment_parser)

    reopen_parser = sub.add_parser("reopen", help="Reopen a closed issue.")
    reopen_parser.add_argument("id", type=_non_blank)
    _add_write_flags(reopen_parser)

    return parser


def _store_path() -> Path:
    return Path(os.environ.get("TBHBDEV_ISSUE_STORE", ".tbhbdev/issues.json"))


def _load_store(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        msg = f"cannot read issue store: {exc}"
        raise _UnavailableError(msg) from exc
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        msg = "invalid issue store format"
        raise _UnavailableError(msg)
    return cast("dict[str, object]", data)


def _find_issue(
    issues: list[dict[str, object]], issue_id: str
) -> tuple[int, dict[str, object]]:
    for index, item in enumerate(issues):
        if item.get("id") == issue_id:
            return index, item
    msg = f"issue {issue_id} not found"
    raise _RefusalError(msg)


def _run_read(args: argparse.Namespace, store_path: Path) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise _UnavailableError(msg)
    store = _load_store(store_path)
    if args.offline and store.get("allow_offline") is False:
        msg = "offline reads are disabled for this store"
        raise _RefusalError(msg)
    issues = cast("list[dict[str, object]]", store["issues"])
    if args.verb == "list":
        end = args.cursor + args.limit if args.limit is not None else None
        page = issues[args.cursor : end]
        if args.json:
            return json.dumps({"issues": page})
        return (
            "\n".join(
                f"{item.get('id')}\t{item.get('state')}\t{item.get('title')}"
                for item in page
            )
            or "(no issues)"
        )
    _, item = _find_issue(issues, args.id)
    if args.json:
        return json.dumps(item)
    return (
        f"{item.get('id')}: {item.get('title')}"
        f" [{item.get('state')}] (v{item.get('version')})"
    )


def _run_write(args: argparse.Namespace, store_path: Path) -> str:
    store = _load_store(store_path)
    issues = cast("list[dict[str, object]]", store["issues"])
    index, item = _find_issue(issues, args.id)
    if args.if_version is not None and item.get("version") != args.if_version:
        msg = f"version mismatch: expected {args.if_version}, got {item.get('version')}"
        raise _RefusalError(msg)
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
            raise _RefusalError(msg)
        updated["state"] = "open"
    updated["version"] = cast("int", updated.get("version", 0)) + 1
    if args.request_id is not None:
        updated["last_request_id"] = args.request_id
    if not args.dry_run:
        issues[index] = updated
        store_path.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")
    return json.dumps({"dry_run": args.dry_run, "issue": updated})


def _run_github_read(args: argparse.Namespace, filters: dict[str, str]) -> int:
    if args.verb == "list" and (args.offline or args.snapshot):
        msg = "GitHub list options require a live read"
        raise _UsageError(msg)
    ref = args.ref if args.verb == "view" else None
    if ref is not None and "#" in ref and (ref := _qualified_ref(ref)) is None:
        msg = "expected a qualified address of the form owner/repo#N"
        raise _UsageError(msg)
    repos = args.repo or []
    if not repos and not isinstance(ref, IssueRef):
        done = close.gh(
            ["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]
        )
        if done.returncode or not done.stdout.strip():
            msg = "cannot resolve the current GitHub repository; supply --repo"
            raise _UnavailableError(msg)
        repos = [done.stdout.strip()]
    repos = [close.issue_repository(repo) for repo in repos]
    rows, problems = github_issues.read_github_issues(
        repos, ref, args.include or [], filters
    )
    if ref is not None:
        if len(rows) > 1 or not (rows or problems):
            addresses = ", ".join(str(row["address"]) for row in rows)
            msg = (
                f"ambiguous alias {ref}: {addresses}"
                if rows
                else f"issue {ref} not found"
            )
            raise _RefusalError(msg)
        result: dict[str, object] = {"issue": next(iter(rows), None)}
    else:
        end = args.cursor + args.limit if args.limit is not None else len(rows)
        rows, cursor = rows[args.cursor : end], end if end < len(rows) else None
        result = {"issues": rows, "next_cursor": cursor}
    if args.json:
        print(
            json.dumps(
                {"schema_version": 1, "complete": not problems, "problems": problems}
                | result
            )
        )
    else:
        for row in rows:
            print(
                f"{row['id'] or '-'}\t{row['address']}\t{row['state']}\t{row['title']}"
            )
            for section in args.include or []:
                print(f"{section}: {json.dumps(row[section], ensure_ascii=False)}")
        if not rows and not problems:
            print("(no issues)")
        sys.stderr.writelines(f"{problem}\n" for problem in problems)
    return EXIT_UNAVAILABLE if problems else EXIT_OK


def _run_new(argv: list[str], prog: str) -> int:
    try:
        args = _build_new_parser(prog).parse_args(argv)
        if args.verb == "view":
            return _run_github_read(args, {})
        if args.verb == "list":
            filters = {
                name: value
                for name in github_issues.FILTERS
                if (value := getattr(args, name)) is not None
            }
            if args.repo or args.fresh or args.include or filters:
                return _run_github_read(args, filters)
        store_path = _store_path()
        if args.verb in READ_VERBS:
            output = _run_read(args, store_path)
        else:
            output = _run_write(args, store_path)
    except (_UsageError, argparse.ArgumentTypeError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except _RefusalError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except _UnavailableError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    print(output)
    return EXIT_OK


def _object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        message = f"{label} must be a JSON object"
        raise TypeError(message)
    return cast("dict[str, object]", value)


def _array(value: object, label: str) -> list[object]:
    if not isinstance(value, list):
        message = f"{label} must be a JSON array"
        raise TypeError(message)
    return cast("list[object]", value)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str):
        message = f"{label} must be a string"
        raise TypeError(message)
    return value


def _uuid(value: str) -> UUID | None:
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    return parsed if parsed.version in (4, 7) else None


def _index[T](claims: Iterable[tuple[int, T]]) -> dict[T, set[int]]:
    rows: defaultdict[T, set[int]] = defaultdict(set)
    for row, key in claims:
        rows[key].add(row)
    return rows


def _sources(rows: set[int], names: list[str]) -> str:
    return ", ".join(sorted(names[row] for row in rows))


def report_aliases(
    entries: list[dict[str, object]],
    names: list[str],
    parsed: list[UUID | None],
    ids: dict[UUID, set[int]],
    id_map: dict[str, object],
) -> tuple[list[str], list[str]]:
    """Resolve historical and declared aliases against the same records."""
    aliases = _index(
        (row, _text(alias, "alias name"))
        for row, entry in enumerate(entries)
        for alias in _array(entry.get("aliases", []), "record aliases")
    )
    sources = _index(enumerate(names))
    unmatched_ids = {}
    for alias, value in id_map.items():
        raw_id = _text(value, "mapped ID").strip()
        id_ = _uuid(raw_id)
        rows = ids.get(id_, set()) if id_ is not None else set()
        if not rows:
            unmatched_ids[alias] = raw_id
        # A consistent mapping for a current name does not introduce an alias.
        if alias in aliases or not rows.intersection(sources.get(alias, ())):
            aliases.setdefault(alias, set()).update(rows)
    report = []
    findings = []
    for alias, claimed_rows in sorted(aliases.items()):
        rows = claimed_rows.union(sources.get(alias, ()))
        match list(rows):
            case []:
                findings.append(f"Unresolved alias {alias}: {unmatched_ids[alias]}")
            case [row] if alias in unmatched_ids:
                findings.append(
                    f"Unresolved alias {alias}: {unmatched_ids[alias]}, {names[row]}"
                )
            case [row] if parsed[row] is None:
                findings.append(f"Unresolved alias {alias}: {names[row]}")
            case [row]:
                report.append(f"Alias {alias}: {names[row]} ({parsed[row]})")
            case _:
                findings.append(f"Ambiguous alias {alias}: {_sources(rows, names)}")
    return report, findings


def check_ids(entries: list[dict[str, object]], id_map: dict[str, object]) -> int:
    """Report identities and aliases in one inventory of all record sources."""
    names = [_text(entry.get("name"), "record name") for entry in entries]
    values = [
        "" if (value := entry.get("id")) is None else _text(value, "record ID").strip()
        for entry in entries
    ]
    parsed = list(map(_uuid, values))
    ids = _index((row, id_) for row, id_ in enumerate(parsed) if id_ is not None)
    alias_report, alias_findings = report_aliases(entries, names, parsed, ids, id_map)
    report = []
    findings = [
        f"Invalid ID {value}: {name}" if value else f"Blank ID: {name}"
        for name, value, id_ in zip(names, values, parsed, strict=True)
        if id_ is None
    ]
    for id_, rows in sorted(ids.items()):
        owners = _sources(rows, names)
        report.append(f"UUID v{id_.version} {id_}: {owners}")
        if len(rows) > 1:
            findings.append(f"Duplicate ID {id_}: {owners}")
    findings.extend(alias_findings)
    sys.stdout.writelines(f"{line}\n" for line in report + alias_report)
    sys.stderr.writelines(f"{line}\n" for line in findings)
    return int(bool(findings))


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
        return issue_check.run(args.source, json_output=args.json, schemas=args.schemas)
    if args.command == "ids":
        try:
            inventory = _object(
                json.loads(args.file.read_text(encoding="utf-8")), "inventory"
            )
            entries = _array(inventory.get("entries"), "entries")
            return check_ids(
                [_object(entry, "entry") for entry in entries],
                _object(inventory.get("id_map", {}), "id_map"),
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


def _qualified_ref(source: str) -> IssueRef | None:
    match = _REFERENCE.fullmatch(source)
    return (
        IssueRef(match["owner"], match["repo"], int(match["number"])) if match else None
    )


def _read(source: str) -> tuple[str, str | None]:
    """Return the text to lint and the type the source names, if any."""
    if source == "-":
        return sys.stdin.read(), None
    if (ref := _qualified_ref(source)) is None:
        return Path(source).read_text(encoding="utf-8"), None
    issue = GhClient().rest("GET", ref.path)
    issue_type = issue.get("type")
    name = issue_type.get("name") if isinstance(issue_type, dict) else None
    return f"# {issue['title']}\n\n{issue.get('body') or ''}", name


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
