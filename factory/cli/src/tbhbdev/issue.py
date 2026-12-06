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
