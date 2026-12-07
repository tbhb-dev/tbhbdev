"""Issue staging, audit, read, and write commands."""

import argparse
import fcntl
import json
import os
import re
import subprocess  # nosec B404
import sys
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NoReturn, cast, override
from uuid import UUID, uuid4

from tbhbdev import (
    content_vet,
    issue_check,
    issue_ids,
    issue_import,
    issue_move_touches,
    issue_record_audit,
    issue_status,
)
from tbhbdev.content import issue_client, issue_relations
from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import GitHubClient, SubprocessError, visibility
from tbhbdev.content.issues import IssueRef, WorkNote
lazy from tbhbdev.pull_request import close

_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_NOTE = re.compile(r"\A---(\r?\n)(.*?)^---[ \t]*(?=\r?$)", re.MULTILINE | re.DOTALL)
_PUBLIC_REPO = "tbhb-dev/tbhbdev"

EXIT_STALE = 75

READ_VERBS = frozenset({"list", "show"})
WRITE_VERBS = frozenset({"update", "comment", "reopen"})
NEW_VERBS = READ_VERBS | WRITE_VERBS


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


def _run_read(args: argparse.Namespace) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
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
    writer = os.environ.get("TBHBDEV_ISSUE_WRITER")
    match = _REFERENCE.fullmatch(args.id)
    if writer == "github" or (writer is None and args.verb == "comment" and match):
        if match is None or args.if_sha is not None or args.lock_held:
            msg = "GitHub writes require owner/repo#N and accept no vault flags"
            raise _UsageError(msg)
        ref = IssueRef(match["owner"], match["repo"], int(match["number"]))
        return _run_github(args, ref)
    if writer not in (None, "vault"):
        msg = "TBHBDEV_ISSUE_WRITER must be vault or github"
        raise _UsageError(msg)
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
    return Path(os.environ.get("TBHBDEV_ISSUE_STORE", default))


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
    with nullcontext() if args.lock_held else (vault / ".lock").open("a") as lock:
        if lock is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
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
        output = _run_read(args) if args.verb in READ_VERBS else _run_write(args)
    except (_UsageError, content.Refused) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        if isinstance(exc, _StaleNote):
            return EXIT_STALE
        return 64 if isinstance(exc, _UsageError) else 1
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        request = getattr(args, "request_id", None)
        suffix = f" (request ID {request})" if request else ""
        print(f"{prog}: {exc}{suffix}", file=sys.stderr)
        return 2
    print(output)
    return 0


def _verify_created_issue(
    current: content.Json, payload: content.Json, marker: str
) -> None:
    labels = current.get("labels")
    names = (
        [
            label.get("name") if isinstance(label, dict) else None
            for label in cast("list[object]", labels)
        ]
        if isinstance(labels, list)
        else None
    )
    body = current.get("body")
    checks = {
        "title": current.get("title") == payload["title"],
        "type": issue_check.issue_type_name(current) == payload["type"],
        "labels": names is not None
        and all(isinstance(name, str) for name in names)
        and set(names) == set(cast("list[str]", payload["labels"])),
        "UUID": isinstance(body, str) and marker in body.splitlines(),
    }
    if mismatch := ", ".join(field for field, matches in checks.items() if not matches):
        msg = f"GitHub issue verification failed for {mismatch}"
        raise content.Refused(msg)


def _create_on_github(args: argparse.Namespace, receipt: content.Json) -> None:
    caller = "tbhbdev issue create"
    if args.reason is not None:
        caller += f": {args.reason}"
    body = args.body_file.read_text(encoding="utf-8")
    close.validate_issue(args, body)
    marker = f"<!-- tbhbdev-issue-id:{receipt['request_id']} -->"
    # Keep the same source-only frontmatter redaction as the existing writer.
    body = content._outgoing_body(body)  # noqa: SLF001
    body = f"{body.rstrip()}\n\n{marker}"
    payload: content.Json = {
        "title": args.title,
        "body": body,
        "type": args.type,
        "labels": args.label,
    }
    api = GitHubClient()
    visibility_name = visibility(api, _PUBLIC_REPO)
    for text, what in (
        (args.title, "issue title"),
        (body, "issue body"),
        (args.type, "issue type"),
        *((label, "issue label") for label in args.label),
    ):
        content.check_text(api, text, what, visibility_name, repo=_PUBLIC_REPO)
    parent = None
    if args.parent is not None:
        repo, number = args.parent
        owner, name = (repo or _PUBLIC_REPO).split("/")
        parent = IssueRef(owner, name, number)
        if args.type == "Task":
            close.task_parent.check_task_parent(parent, client=api)
    if args.dry_run:
        if args.json:
            receipt["preview"] = payload
        else:
            print(json.dumps(payload))
        return

    request_id = cast("str", receipt["request_id"])
    pending = cast("list[str]", receipt["pending_steps"])
    journal = content.issue_journal.IssueJournal()
    with journal.request(request_id):
        ref = content.issue_create.create_issue(
            (api, _PUBLIC_REPO, payload, caller), (None, None)
        )
    receipt["issue_id"] = ref.issue_id
    pending.remove("create_issue")
    _verify_created_issue(api.rest("GET", ref.path), payload, marker)
    pending.remove("verify_issue")
    if not args.json:
        print(f"https://github.com/{ref.owner}/{ref.repo}/issues/{ref.number}")
        print(ref.number, flush=True)
    if parent is not None:
        with journal.request(f"{request_id}:parent"):
            content.link_sub_issue(parent, ref, client=api, caller=caller)
        pending.remove("link_parent")


def _run_create(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=f"{prog} create")
    close.add_creation_arguments(parser)
    parser.add_argument(
        "--request-id", type=UUID, help="UUID to reserve before writing."
    )
    parser.add_argument("--json", action="store_true", help="Print the issue receipt.")
    args = parser.parse_args(argv)
    if args.repo.casefold() != _PUBLIC_REPO:
        if args.request_id is not None or args.json:
            parser.error(f"--request-id and --json require --repo {_PUBLIC_REPO}")
        close.trailer(os.environ)
        return close.write_issue(args)

    args.repo = _PUBLIC_REPO
    request_id = args.request_id or uuid4()
    if request_id.version not in (4, 7):
        parser.error("--request-id must be a UUID v4 or v7")
    pending = ["create_issue", "verify_issue"]
    if args.parent is not None:
        pending.append("link_parent")
    receipt: content.Json = {
        "request_id": str(request_id),
        "issue_id": None,
        "pending_steps": pending,
    }
    try:
        if os.environ.get("TBHBDEV_ISSUE_WRITER") != "github":
            msg = (
                f"{_PUBLIC_REPO} uses the local vault as its issue tracker; "
                "create a local issue file instead of a GitHub issue"
            )
            raise content.Refused(msg)
        if args.type in {"Incident", "Problem", "Request", "Decision"}:
            msg = f"{args.type} issues use a separate app"
            raise content.Refused(msg)
        _create_on_github(args, receipt)
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, end="", file=sys.stderr)
        return exc.returncode
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        if args.json:
            receipt["status"] = "pending" if pending else "completed"
            print(json.dumps(receipt))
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
    match = _REFERENCE.fullmatch(source)
    if match is None:
        print(f"{prog}: expected owner/repo#N, got {source!r}", file=sys.stderr)
        return 2
    ref = IssueRef(match["owner"], match["repo"], int(match["number"]))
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
    match = _REFERENCE.fullmatch(source)
    if match is None:
        return Path(source).read_text(encoding="utf-8"), None
    ref = IssueRef(match["owner"], match["repo"], int(match["number"]))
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


_STAGED = frozenset(
    {
        "import",
        "ids",
        "lint",
        "check",
        "relations-audit",
        "record-audit",
        "move-touches",
    }
)


def main(argv: list[str], prog: str) -> int:
    """Dispatch issue commands to their implementations."""
    if argv[:1] == ["create"]:
        return _run_create(argv[1:], prog)
    if argv and argv[0] in _STAGED:
        return _run_staged(argv, prog)
    if argv and argv[0] in NEW_VERBS:
        return _run_new(argv, prog)
    return close.main(["issue", *argv], prog=prog)
