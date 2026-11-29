# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import json
from typing import TYPE_CHECKING

import pytest

from private import gft_lint
from private.gft_lint import Event, Model, Node

if TYPE_CHECKING:
    from pathlib import Path

NODES: list[Node] = [
    {"id": "R", "output": {"pr": "merged"}, "children": ["S", "D"]},
    {"id": "S", "output": {"pr": ["open", "merged"]}},
    {"id": "D", "output": {"pr": "open"}, "implicit_dont_act": True, "triggers": [{}]},
]
EVENTS: list[Event] = [
    {"id": "TOP", "children": ["L1", "L2"]},
    {"id": "L1", "variables": ["pr"]},
    {"id": "L2"},
]
FILES = {
    "one.json": {"nodes": NODES[:2]},
    "two.json": {"nodes": NODES[2:]},
    "variables.json": {"variables": [{"id": "pr"}]},
    "fault_tree.json": {"events": EVENTS},
}


def model(nodes: list[Node] = NODES, events: list[Event] = EVENTS) -> Model:
    return Model(
        [{"nodes": nodes[:2]}, {"nodes": nodes[2:]}],
        {"variables": [{"id": "pr"}]},
        {"events": events},
    )


def test_clean_model_has_no_findings() -> None:
    assert gft_lint.lint(model()) == []


@pytest.mark.parametrize(
    ("rule", "nodes", "events", "expected"),
    [
        (
            "unique-node-id",
            [*NODES, {"id": "S", "output": {}}],
            EVENTS,
            ["S: node id is used more than once"],
        ),
        (
            "unresolved-child",
            [{"id": "R", "output": {}, "children": ["GONE"]}],
            EVENTS,
            ["R: child GONE is no node"],
        ),
        (
            "unregistered-variable",
            [{"id": "R", "output": {"ci": "green"}}],
            [{"id": "L", "variables": ["gone"]}],
            [
                "R: state variable ci is not registered",
                "L: state variable gone is not registered",
            ],
        ),
    ],
)
def test_rule(
    rule: str, nodes: list[Node], events: list[Event], expected: list[str]
) -> None:
    assert gft_lint.RULES[rule](model(nodes, events)) == expected


EXPECT = [f"{k}={v}" for k, v in gft_lint.counts(model(), []).items()]


def run(tmp_path: Path, expect: list[str], two: object = FILES["two.json"]) -> int:
    argv = ["--state-variables", "variables.json", "--fault-tree", "fault_tree.json"]
    argv += ["--tree", "one.json", "--tree", "two.json"]
    for name, data in FILES.items():
        (tmp_path / name).write_text(json.dumps(two if name == "two.json" else data))
    argv = [str(tmp_path / a) if a.endswith(".json") else a for a in argv]
    return gft_lint.main([*argv, *(x for item in expect for x in ("--expect", item))])


def test_main_passes_when_every_count_matches(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, EXPECT) == 0
    assert capsys.readouterr().out == "gft_lint: ok\n"


def test_main_prints_the_report_when_counts_differ(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gone = {"nodes": [{**NODES[2], "children": ["GONE"]}]}
    assert run(tmp_path, [e.replace("nodes=3", "nodes=4") for e in EXPECT], gone) == 1
    assert capsys.readouterr().out.splitlines() == [
        "gft_lint: nodes 3",
        "gft_lint: phases 2",
        "gft_lint: triggers 1",
        "gft_lint: fault_tree_leaves 2",
        "gft_lint: state_variables 1",
        "gft_lint: errors 1",
        "gft_lint: implicit_dont_act 1",
        "gft_lint: error unresolved-child D: child GONE is no node",
        "gft_lint: FAIL nodes: expected 4, got 3",
        "gft_lint: FAIL errors: expected 0, got 1",
    ]
