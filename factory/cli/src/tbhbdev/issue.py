"""Issue staging, read, write, and snapshot relation audit commands."""

import argparse
import json
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast, override

from tbhbdev import issue_import
lazy from tbhbdev.pull_request import close

if TYPE_CHECKING:
    from collections.abc import Mapping

MAX_CHILDREN = 100


@dataclass(frozen=True)
class _SnapshotNode:
    id: str
    restricted: bool
    parent: str
    blocked_by: tuple[str, ...]


def _fail(message: str) -> NoReturn:
    raise ValueError(message)


def _string_list(entry: dict[str, object], key: str) -> tuple[str, ...]:
    raw = entry.get(key, [])
    if not isinstance(raw, list):
        _fail(f"{key} must be a list")
    items = cast("list[object]", raw)
    result: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item:
            _fail(f"{key} entries must be non-empty strings")
        result.append(item)
    return tuple(result)


def _parse_node(item: object, known: Mapping[str, _SnapshotNode]) -> _SnapshotNode:
    if not isinstance(item, dict):
        _fail("issue entry must be a JSON object")
    entry = cast("dict[str, object]", item)
    issue_id = entry.get("id")
    if not isinstance(issue_id, str) or not issue_id:
        _fail("issue id must be a non-empty string")
    if issue_id in known:
        _fail(f"duplicate issue id: {issue_id}")
    parent = entry.get("parent")
    if parent is not None and not isinstance(parent, str):
        _fail(f"parent for {issue_id} must be a string or null")
    restricted = entry.get("restricted", False)
    if not isinstance(restricted, bool):
        _fail(f"restricted for {issue_id} must be a boolean")
    return _SnapshotNode(
        id=issue_id,
        restricted=restricted or entry.get("state") == "restricted",
        parent=parent or "",
        blocked_by=_string_list(entry, "blocked_by"),
    )


def _load_snapshot(path: Path) -> dict[str, _SnapshotNode]:
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        _fail("snapshot must be a JSON object")
    data = cast("dict[str, object]", raw)
    if data.get("incomplete") is True:
        _fail("snapshot is incomplete")
    raw_issues = data.get("issues")
    if not isinstance(raw_issues, list):
        _fail("snapshot issues must be a list")
    nodes: dict[str, _SnapshotNode] = {}
    for item in cast("list[object]", raw_issues):
        node = _parse_node(item, nodes)
        nodes[node.id] = node
    return nodes


def _canonical_cycle(cycle: list[str]) -> tuple[str, ...]:
    min_idx = min(range(len(cycle)), key=cycle.__getitem__)
    return tuple(cycle[min_idx:] + cycle[:min_idx])


class _CycleFinder:
    def __init__(self, edges: Mapping[str, tuple[str, ...]]) -> None:
        self.edges = edges
        self.state: dict[str, int] = {}
        self.stack: list[str] = []
        self.pos: dict[str, int] = {}
        self.frames: list[tuple[str, int]] = []
        self.seen: set[tuple[str, ...]] = set()
        self.cycles: list[tuple[str, ...]] = []

    def push(self, node: str) -> None:
        self.state[node] = 1
        self.pos[node] = len(self.stack)
        self.stack.append(node)
        self.frames.append((node, 0))

    def pop(self, node: str) -> None:
        self.frames.pop()
        self.stack.pop()
        self.pos.pop(node)
        self.state[node] = 2

    def record(self, target: str) -> None:
        canonical = _canonical_cycle(self.stack[self.pos[target] :])
        if canonical not in self.seen:
            self.seen.add(canonical)
            self.cycles.append((*canonical, canonical[0]))

    def step(self) -> None:
        node, idx = self.frames[-1]
        targets = self.edges.get(node, ())
        if idx >= len(targets):
            self.pop(node)
            return
        self.frames[-1] = (node, idx + 1)
        target = targets[idx]
        target_state = self.state.get(target, 0)
        if target_state == 1:
            self.record(target)
        elif target_state == 0 and target in self.edges:
            self.push(target)

    def run(self) -> list[tuple[str, ...]]:
        for start in self.edges:
            if self.state.get(start, 0) == 0:
                self.push(start)
                while self.frames:
                    self.step()
        return self.cycles


def _find_cycles(edges: Mapping[str, tuple[str, ...]]) -> list[tuple[str, ...]]:
    return _CycleFinder(edges).run()


def _endpoint_findings(
    node: _SnapshotNode, nodes: Mapping[str, _SnapshotNode]
) -> list[issue_import.Finding]:
    findings: list[issue_import.Finding] = []
    for target in node.blocked_by:
        endpoint = nodes.get(target)
        if endpoint is None:
            findings.append(
                issue_import.Finding(node.id, f"unresolved blocker {target}")
            )
        elif endpoint.restricted:
            findings.append(
                issue_import.Finding(node.id, f"restricted endpoint {target}")
            )
    parent_node = nodes.get(node.parent)
    if parent_node is not None and parent_node.restricted:
        findings.append(
            issue_import.Finding(node.id, f"restricted endpoint {node.parent}")
        )
    return findings


def _audit_relations(nodes: dict[str, _SnapshotNode]) -> list[issue_import.Finding]:
    findings: list[issue_import.Finding] = []
    children_by_parent: dict[str, set[str]] = defaultdict(set)
    for node in nodes.values():
        findings.extend(_endpoint_findings(node, nodes))
        if node.parent:
            children_by_parent[node.parent].add(node.id)
    findings.extend(
        issue_import.Finding(
            parent_id, f"parent exceeds {MAX_CHILDREN} children", len(children)
        )
        for parent_id, children in children_by_parent.items()
        if len(children) > MAX_CHILDREN
    )
    relation_graphs = (
        ("blocked-by", {nid: node.blocked_by for nid, node in nodes.items()}),
        (
            "parent",
            {nid: (node.parent,) if node.parent else () for nid, node in nodes.items()},
        ),
    )
    for relation, edges in relation_graphs:
        findings.extend(
            issue_import.Finding(cycle[0], f"{relation} cycle: {' -> '.join(cycle)}")
            for cycle in _find_cycles(edges)
        )
    return findings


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


def _run_import(file: Path, prog: str) -> int:
    try:
        blocks, findings = issue_import.read(file.read_text(encoding="utf-8"))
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


def _run_relations_audit(file: Path, prog: str) -> int:
    try:
        nodes = _load_snapshot(file)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"{prog}: cannot read issue snapshot: {exc}", file=sys.stderr)
        return 2
    findings = _audit_relations(nodes)
    for finding in findings:
        print(f"Refused {finding}", file=sys.stderr)
    if findings:
        return 1
    print(f"Audited {len(nodes)} issues.")
    return 0


def main(argv: list[str], prog: str) -> int:
    """Check staged issue blocks, audit relations, or run an issue read or write."""
    verb = argv[:1]
    if verb and verb[0] in NEW_VERBS:
        return _run_new(argv, prog)
    if verb not in (["import"], ["relations-audit"]):
        return close.main(["issue", *argv], prog=prog)
    parser = argparse.ArgumentParser(prog=prog, description="Work with issue drafts.")
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("import", help="Check staged issue blocks.")
    stage.add_argument("file", type=Path)
    stage.add_argument("--check", action="store_true", required=True)
    audit = commands.add_parser(
        "relations-audit", help="Audit issue relations on a snapshot."
    )
    audit.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.command == "relations-audit":
        return _run_relations_audit(args.file, prog)
    return _run_import(args.file, prog)
