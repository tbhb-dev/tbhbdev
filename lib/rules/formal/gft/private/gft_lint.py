# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Lint goal-function tree data and compare its counts with the expected ones.

Usage: gft_lint.py --tree PATH... --state-variables PATH --fault-tree PATH
                   --expect COUNT=N...

The CUE schemas check the shape of each file before this runs, so the lint
trusts the shape and checks what a schema cannot: ids, references, the state
variable registry. A rule is a
function in RULES that returns its findings. The run prints one line when
every count matches its expected value. Otherwise it prints the report,
every count and each finding, and exits 1.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, NotRequired, TypedDict

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence


class Node(TypedDict):
    id: str
    output: dict[str, str | list[str]]
    children: NotRequired[list[str]]
    implicit_dont_act: NotRequired[bool]
    triggers: NotRequired[list[dict[str, str]]]


class Event(TypedDict):
    id: str
    children: NotRequired[list[str]]
    variables: NotRequired[list[str]]


class Fragment(TypedDict):
    nodes: list[Node]


class Registry(TypedDict):
    variables: list[dict[str, str]]


class FaultTree(TypedDict):
    events: list[Event]


class Model(NamedTuple):
    fragments: list[Fragment]
    registry: Registry
    fault_tree: FaultTree


def _nodes(model: Model) -> list[Node]:
    return [node for fragment in model.fragments for node in fragment["nodes"]]


def _unknown(
    message: str, refs: Iterable[tuple[str, str]], known: set[str]
) -> list[str]:
    return [
        f"{owner}: {message.format(ref)}" for owner, ref in refs if ref not in known
    ]


def unique_node_id(model: Model) -> list[str]:
    counts = Counter(node["id"] for node in _nodes(model))
    return [f"{i}: node id is used more than once" for i, n in counts.items() if n > 1]


def unresolved_child(model: Model) -> list[str]:
    refs = [(n["id"], c) for n in _nodes(model) for c in n.get("children", [])]
    return _unknown("child {} is no node", refs, {n["id"] for n in _nodes(model)})


def unregistered_variable(model: Model) -> list[str]:
    used = [(n["id"], v) for n in _nodes(model) for v in n["output"]]
    used += [
        (e["id"], v) for e in model.fault_tree["events"] for v in e.get("variables", [])
    ]
    known = {v["id"] for v in model.registry["variables"]}
    return _unknown("state variable {} is not registered", used, known)


RULES: dict[str, Callable[[Model], list[str]]] = {
    "unique-node-id": unique_node_id,
    "unresolved-child": unresolved_child,
    "unregistered-variable": unregistered_variable,
}


def lint(model: Model) -> list[str]:
    return [f"{name} {f}" for name, rule in RULES.items() for f in rule(model)]


def counts(model: Model, findings: Sequence[str]) -> dict[str, int]:
    nodes = _nodes(model)
    return {
        "nodes": len(nodes),
        "phases": len(model.fragments),
        "triggers": sum(len(node.get("triggers", [])) for node in nodes),
        "fault_tree_leaves": sum(
            not e.get("children") for e in model.fault_tree["events"]
        ),
        "state_variables": len(model.registry["variables"]),
        "errors": len(findings),
        "implicit_dont_act": sum(bool(n.get("implicit_dont_act")) for n in nodes),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gft_lint")
    parser.add_argument("--tree", type=Path, action="append", required=True)
    parser.add_argument("--state-variables", type=Path, required=True)
    parser.add_argument("--fault-tree", type=Path, required=True)
    parser.add_argument("--expect", action="append", default=[])
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    pairs = (item.partition("=") for item in args.expect)
    expected = {name: int(value) for name, _, value in pairs}
    fragments: list[Fragment] = [json.loads(p.read_text("utf-8")) for p in args.tree]
    registry: Registry = json.loads(args.state_variables.read_text("utf-8"))
    tree: FaultTree = json.loads(args.fault_tree.read_text("utf-8"))
    model = Model(fragments, registry, tree)
    findings = lint(model)
    got = counts(model, findings)
    wrong = [name for name in got if got[name] != expected[name]]
    if not wrong:
        print("gft_lint: ok")
        return 0
    for name, count in got.items():
        print(f"gft_lint: {name} {count}")
    for f in findings:
        print(f"gft_lint: error {f}")
    for name in wrong:
        print(f"gft_lint: FAIL {name}: expected {expected[name]}, got {got[name]}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
