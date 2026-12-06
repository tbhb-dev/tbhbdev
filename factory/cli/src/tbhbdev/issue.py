"""Issue staging, note resolution, and read and write commands."""

import argparse
import json
import os
import posixpath
import sys
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, NoReturn, TypedDict, cast, override
from urllib.parse import unquote

from tbhbdev import issue_import
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Callable


EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_UNAVAILABLE = 2
EXIT_USAGE = 64

READ_VERBS = frozenset({"list", "show"})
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


def _add_write_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--request-id", type=_non_blank, default=None)
    parser.add_argument("--if-version", type=_positive_int, default=None)


def _build_new_parser(prog: str) -> _Parser:
    parser = _Parser(prog=prog, description="Read and update issues.")
    sub = parser.add_subparsers(dest="verb", required=True)

    list_parser = sub.add_parser("list", help="List issues.")
    _add_read_flags(list_parser)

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


def _run_new(argv: list[str], prog: str) -> int:
    try:
        args = _build_new_parser(prog).parse_args(argv)
        store_path = _store_path()
        if args.verb in READ_VERBS:
            output = _run_read(args, store_path)
        else:
            output = _run_write(args, store_path)
    except _UsageError as exc:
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


class ResolverRow(TypedDict):
    path: str
    slug: str
    id: str
    address: str
    aliases: list[str]


def _alias(target: str) -> str:
    if target.startswith("[[") and target.endswith("]]"):
        target = target[2:-2].partition("|")[0]
    path = posixpath.normpath(unquote(target.partition("#")[0]))
    while path.startswith("../"):
        path = path.removeprefix("../")
    return path.lstrip("/").removesuffix(".md")


def _resolver(args: argparse.Namespace, prog: str) -> int:
    state = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not state.is_absolute():
        state = Path.home() / ".local" / "state"
    index = state / "tbhbdev" / "issue-resolver" / "index.json"
    try:
        if args.command == "import":
            manifest = issue_import.read_manifest(args.file)
            entries = cast("list[dict[str, str]]", manifest["entries"])
            id_map = cast("dict[str, str]", manifest["id_map"])
            aliases: defaultdict[str, list[str]] = defaultdict(list)
            for path, id_ in id_map.items():
                aliases[id_].append(_alias(path))
            rows: list[ResolverRow] = [
                {
                    "path": entry["name"],
                    "slug": Path(entry["name"]).stem,
                    "id": entry["id"],
                    "address": entry.get("address", ""),
                    "aliases": aliases[entry["id"]],
                }
                for entry in entries
            ]
            index.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            index.parent.chmod(0o700)
            with TemporaryDirectory(dir=index.parent) as directory:
                temporary = Path(directory) / index.name
                temporary.write_text(json.dumps(rows) + "\n", encoding="utf-8")
                temporary.chmod(0o600)
                temporary.replace(index)
            print(f"Indexed {len(rows)} issue sources.")
            return 0
        rows = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"{prog}: cannot load issue resolver: {exc}", file=sys.stderr)
        return 2
    reference = _alias(args.reference)
    matches = [
        row
        for row in rows
        if reference in (row["slug"], *row["aliases"])
        or any(reference == alias.rpartition("/")[2] for alias in row["aliases"])
    ]
    if len(matches) > 1:
        print(f"{prog}: ambiguous alias {args.reference!r}", file=sys.stderr)
    elif not matches:
        print(f"{prog}: no issue matches {args.reference!r}", file=sys.stderr)
    elif address := matches[0]["address"]:
        print(address)
        return 0
    else:
        print(f"{prog}: no GitHub address for {args.reference!r}", file=sys.stderr)
    return 1


def _check(args: argparse.Namespace, prog: str) -> int:
    try:
        blocks, findings = issue_import.read(args.file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        print(f"{prog}: cannot read issue blocks: {exc}", file=sys.stderr)
        return 2
    findings.extend(issue_import.check(blocks))
    for finding in findings:
        print(f"Refused {finding}", file=sys.stderr)
    for block in blocks.values():
        if issue_import.title_warning(block):
            print(f"Warning {block.id}: title shape", file=sys.stderr)
    if findings:
        return 1
    print(f"Checked {len(blocks)} issue blocks.")
    return 0


def _run_notes(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=prog, description="Work with issue notes.")
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("import", help="Check blocks or index a manifest.")
    stage.add_argument("file", type=Path, help="Staged blocks or frozen manifest.")
    mode = stage.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_const",
        const=_check,
        dest="run",
        help="Check staged blocks.",
    )
    mode.add_argument(
        "--rebuild-resolver",
        action="store_const",
        const=_resolver,
        dest="run",
        help="Index a frozen manifest.",
    )
    view = commands.add_parser("view", help="Find the GitHub address of an old note.")
    view.add_argument("reference", help="Old note path, slug, or link target.")
    view.set_defaults(run=_resolver)
    args = parser.parse_args(argv)
    run = cast("Callable[[argparse.Namespace, str], int]", args.run)
    return run(args, prog)


def main(argv: list[str], prog: str) -> int:
    """Check staged blocks, resolve imported notes, or manage issues."""
    verb = argv[:1]
    if verb in (["import"], ["view"]):
        return _run_notes(argv, prog)
    if verb and verb[0] in NEW_VERBS:
        return _run_new(argv, prog)
    return close.main(["issue", *argv], prog=prog)
