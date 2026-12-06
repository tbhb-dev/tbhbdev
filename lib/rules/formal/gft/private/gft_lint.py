# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Lint goal-function tree data and compare its counts with the expected ones.

Usage: gft_lint.py --tree PATH... --state-variables PATH --fault-tree PATH
                   --expect COUNT=N...

The CUE schemas check the shape of each file before the lint checks identifiers,
references and the structure of the assembled model. A rule is a function in
RULES that returns its findings. The run prints one line when
every count matches its expected value. Otherwise it prints the report,
every count and each finding, and exits 1.
"""

import argparse
import json
from collections import Counter
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence


class Trigger(TypedDict):
    id: str
    leaf: str


class Node(TypedDict):
    id: str
    output: dict[str, str | list[str]]
    children: NotRequired[list[str]]
    detection: NotRequired[bool]
    gate: NotRequired[str]
    implicit_dont_act: NotRequired[bool]
    role: NotRequired[str]
    triggers: NotRequired[list[Trigger]]


class Event(TypedDict):
    id: str
    children: NotRequired[list[str]]
    variables: NotRequired[list[str]]


class Fragment(TypedDict):
    nodes: list[Node]


class Registry(TypedDict):
    variables: list[dict[str, str]]


class FaultTree(TypedDict):
    top_events: list[str]
    events: list[Event]


class Model(NamedTuple):
    fragments: list[Fragment]
    registry: Registry
    fault_tree: FaultTree


def _nodes(model: Model) -> list[Node]:
    return [node for fragment in model.fragments for node in fragment["nodes"]]


def _triggers(model: Model) -> list[Trigger]:
    return [trigger for node in _nodes(model) for trigger in node.get("triggers", [])]


def _leaves(model: Model) -> list[Event]:
    return [event for event in model.fault_tree["events"] if not event.get("children")]


def _used_variables(model: Model) -> list[tuple[str, str]]:
    return [(node["id"], var) for node in _nodes(model) for var in node["output"]] + [
        (event["id"], var)
        for event in model.fault_tree["events"]
        for var in event.get("variables", [])
    ]


def _unknown(
    message: str, refs: Iterable[tuple[str, str]], known: set[str]
) -> list[str]:
    return [
        f"{owner}: {message.format(ref)}" for owner, ref in refs if ref not in known
    ]


def _duplicate_ids(ids: Iterable[str], kind: str) -> list[str]:
    return [
        f"{item}: {kind} id is used more than once"
        for item, count in Counter(ids).items()
        if count > 1
    ]


def unique_node_id(model: Model) -> list[str]:
    return _duplicate_ids((node["id"] for node in _nodes(model)), "node")


def unresolved_child(model: Model) -> list[str]:
    refs = [(n["id"], c) for n in _nodes(model) for c in n.get("children", [])]
    return _unknown("child {} is no node", refs, {n["id"] for n in _nodes(model)})


def unregistered_variable(model: Model) -> list[str]:
    known = {v["id"] for v in model.registry["variables"]}
    return _unknown(
        "state variable {} is not registered", _used_variables(model), known
    )


def unique_trigger_id(model: Model) -> list[str]:
    return _duplicate_ids((trigger["id"] for trigger in _triggers(model)), "trigger")


def trigger_leaf(model: Model) -> list[str]:
    references = ((trigger["id"], trigger["leaf"]) for trigger in _triggers(model))
    return _unknown(
        "event {} is no leaf", references, {leaf["id"] for leaf in _leaves(model)}
    )


def unique_state_variable_id(model: Model) -> list[str]:
    return _duplicate_ids(
        (var["id"] for var in model.registry["variables"]), "state variable"
    )


def unique_event_id(model: Model) -> list[str]:
    return _duplicate_ids(
        (event["id"] for event in model.fault_tree["events"]), "event"
    )


def unresolved_event(model: Model) -> list[str]:
    events = model.fault_tree["events"]
    known = {event["id"] for event in events}
    children = (
        (event["id"], child) for event in events for child in event.get("children", [])
    )
    return _unknown("child {} is no event", children, known) + [
        f"{top}: top event is missing"
        for top in model.fault_tree["top_events"]
        if top not in known
    ]


def implicit_dont_act_role(model: Model) -> list[str]:
    return [
        f"{node['id']}: implicit don't-act requires a decide role"
        for node in _nodes(model)
        if node.get("implicit_dont_act") and node.get("role") != "decide"
    ]


def node_cycle(model: Model) -> list[str]:
    children = {node["id"]: node.get("children", []) for node in _nodes(model)}
    try:
        TopologicalSorter(children).prepare()
    except CycleError as error:
        # The sorter follows edges from children to parents.
        cycle = cast("list[str]", error.args[1])
        return ["node cycle: " + " -> ".join(reversed(cycle))]
    return []


def undetected_path(model: Model) -> list[str]:
    nodes = _nodes(model)
    children = {node["id"]: node.get("children", []) for node in nodes}
    detections = {node["id"] for node in nodes if node.get("detection")}
    pending = list(
        children.keys() - {child for refs in children.values() for child in refs}
    )
    visited: set[str] = set()
    leaves: list[str] = []
    # Walking from every root without crossing a detection finds leaves with
    # at least one uncovered path, even when another path to the same leaf is covered.
    while pending:
        node_id = pending.pop()
        if node_id in visited or node_id in detections or node_id not in children:
            continue
        visited.add(node_id)
        if children[node_id]:
            pending.extend(children[node_id])
        else:
            leaves.append(node_id)
    return [f"{leaf}: path to a root has no detection" for leaf in sorted(leaves)]


def series_order(model: Model) -> list[str]:
    nodes = _nodes(model)
    ranks = {"sense": 0, "decide": 1, "respond": 2}
    ranked = {node["id"]: ranks[node["role"]] for node in nodes if "role" in node}
    findings: list[str] = []
    for node in nodes:
        if node.get("gate") == "OR":
            continue
        order = [ranked[child] for child in node.get("children", []) if child in ranked]
        if order != sorted(order):
            findings.append(
                f"{node['id']}: children must run in sense, decide, respond order"
            )
    return findings


def unused_variable(model: Model) -> list[str]:
    used = {var for _, var in _used_variables(model)}
    return [
        f"{var['id']}: state variable is unused"
        for var in model.registry["variables"]
        if var["id"] not in used
    ]


RULES: dict[str, Callable[[Model], list[str]]] = {
    "unique-node-id": unique_node_id,
    "unresolved-child": unresolved_child,
    "unregistered-variable": unregistered_variable,
    "unique-trigger-id": unique_trigger_id,
    "trigger-leaf": trigger_leaf,
    "unique-state-variable-id": unique_state_variable_id,
    "unique-event-id": unique_event_id,
    "unresolved-event": unresolved_event,
    "implicit-dont-act-role": implicit_dont_act_role,
    "node-cycle": node_cycle,
    "undetected-path": undetected_path,
    "series-order": series_order,
    "unused-variable": unused_variable,
}


def lint(model: Model) -> list[str]:
    return [f"{name} {f}" for name, rule in RULES.items() for f in rule(model)]


def counts(model: Model, findings: Sequence[str]) -> dict[str, int]:
    nodes = _nodes(model)
    return {
        "nodes": len(nodes),
        "phases": len(model.fragments),
        "triggers": len(_triggers(model)),
        "fault_tree_leaves": len(_leaves(model)),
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
