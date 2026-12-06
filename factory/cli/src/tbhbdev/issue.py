"""Stage issues and look up imported notes."""

import argparse
import json
import os
import posixpath
import sys
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, TypedDict, cast
from urllib.parse import unquote

from tbhbdev import issue_import
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Callable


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


def main(argv: list[str], prog: str) -> int:
    """Check staged blocks, resolve imported notes, or manage issues."""
    if argv[:1] not in (["import"], ["view"]):
        return close.main(["issue", *argv], prog=prog)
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
