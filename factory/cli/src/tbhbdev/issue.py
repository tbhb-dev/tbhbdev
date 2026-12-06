"""Issue staging and snapshot relation audit commands."""

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast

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
        if not isinstance(item, dict):
            _fail("issue entry must be a JSON object")
        entry = cast("dict[str, object]", item)
        issue_id = entry.get("id")
        if not isinstance(issue_id, str) or not issue_id:
            _fail("issue id must be a non-empty string")
        if issue_id in nodes:
            _fail(f"duplicate issue id: {issue_id}")
        parent = entry.get("parent")
        if parent is not None and not isinstance(parent, str):
            _fail(f"parent for {issue_id} must be a string or null")
        restricted = entry.get("restricted", False)
        if not isinstance(restricted, bool):
            _fail(f"restricted for {issue_id} must be a boolean")
        nodes[issue_id] = _SnapshotNode(
            id=issue_id,
            restricted=restricted or entry.get("state") == "restricted",
            parent=parent or "",
            blocked_by=_string_list(entry, "blocked_by"),
        )
    return nodes


def _find_cycles(edges: Mapping[str, tuple[str, ...]]) -> list[tuple[str, ...]]:
    state: dict[str, int] = {}
    stack: list[str] = []
    pos: dict[str, int] = {}
    seen: set[tuple[str, ...]] = set()
    cycles: list[tuple[str, ...]] = []
    for start in edges:
        if state.get(start, 0) != 0:
            continue
        frames: list[tuple[str, int]] = [(start, 0)]
        state[start] = 1
        pos[start] = len(stack)
        stack.append(start)
        while frames:
            node, idx = frames[-1]
            targets = edges.get(node, ())
            if idx >= len(targets):
                frames.pop()
                stack.pop()
                pos.pop(node)
                state[node] = 2
                continue
            frames[-1] = (node, idx + 1)
            target = targets[idx]
            target_state = state.get(target, 0)
            if target_state == 1:
                cycle = stack[pos[target] :]
                min_idx = min(range(len(cycle)), key=cycle.__getitem__)
                canonical = tuple(cycle[min_idx:] + cycle[:min_idx])
                if canonical not in seen:
                    seen.add(canonical)
                    cycles.append((*canonical, canonical[0]))
            elif target_state == 0 and target in edges:
                state[target] = 1
                pos[target] = len(stack)
                stack.append(target)
                frames.append((target, 0))
    return cycles


def _audit_relations(nodes: dict[str, _SnapshotNode]) -> list[issue_import.Finding]:
    findings: list[issue_import.Finding] = []
    children_by_parent: dict[str, set[str]] = defaultdict(set)
    for node in nodes.values():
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
        if node.parent:
            children_by_parent[node.parent].add(node.id)
            parent_node = nodes.get(node.parent)
            if parent_node is not None and parent_node.restricted:
                findings.append(
                    issue_import.Finding(node.id, f"restricted endpoint {node.parent}")
                )
    for parent_id, children in children_by_parent.items():
        if len(children) > MAX_CHILDREN:
            findings.append(
                issue_import.Finding(
                    parent_id,
                    f"parent exceeds {MAX_CHILDREN} children",
                    len(children),
                )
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
    """Check staged issue blocks, audit relations, or run an issue write or close."""
    if argv[:1] not in (["import"], ["relations-audit"]):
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
