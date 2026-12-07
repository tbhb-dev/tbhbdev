# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import ast
import json
import os
import sys
import tokenize
from collections import Counter
from itertools import combinations
from pathlib import Path

from comparison import label
from metrics import FUNCTIONS

RANK_LIMIT = 20
PYTHON_DECISIONS = (
    ast.AsyncFor,
    ast.ExceptHandler,
    ast.For,
    ast.If,
    ast.IfExp,
    ast.While,
    ast.match_case,
)


def main(argv: list[str]) -> None:
    root, go_head, history = map(Path, argv)
    go_report = json.loads(go_head.read_text(encoding="utf-8"))
    complexity: dict[str, int] = go_report["files"]
    decisions = (*FUNCTIONS, ast.Lambda, *PYTHON_DECISIONS)
    for path in (root / "src").rglob("*.py"):
        with tokenize.open(path) as file:
            tree = ast.parse(file.read(), filename=str(path))
        score = 0
        for node in ast.walk(tree):
            score += isinstance(node, decisions)
            if isinstance(node, ast.BoolOp):
                score += len(node.values) - 1
            elif isinstance(node, ast.comprehension):
                score += 1 + len(node.ifs)
        complexity[path.relative_to(root).as_posix()] = max(1, score)

    churn: Counter[str] = Counter()
    pairs: Counter[tuple[str, str]] = Counter()
    # `git log --format=tformat:%x00 --name-only -z` starts each path list
    # with two NULs and a newline.
    for change in history.read_bytes().split(b"\0\0\n"):
        files = complexity.keys() & {os.fsdecode(name) for name in change.split(b"\0")}
        churn.update(files)
        pairs.update(combinations(sorted(files), 2))

    coupling = sorted(pairs, key=lambda pair: (-pairs[pair], pair))[:RANK_LIMIT]
    scores = {name: commits * complexity[name] for name, commits in churn.items()}
    hotspots = sorted(scores, key=lambda name: (-scores[name], name))[:RANK_LIMIT]
    rows = [
        "# CLI design history",
        "",
        "Current Python and Go source files in 90 days of non-merge commits.",
        "Paths are relative to `factory/cli`.",
        "",
        "## Change coupling",
        "",
        "Pairs ranked by the number of commits that changed both files.",
        "",
    ]
    rows.extend(
        f"- {label(left)} and {label(right)} · {pairs[left, right]} commits"
        for left, right in coupling
    )
    if not coupling:
        rows.append("No files changed together.")
    rows.extend(
        [
            "",
            "## Hotspots",
            "",
            "Score = commits touching the file times current complexity.",
            "Complexity counts functions and decisions, with a minimum of one.",
            "",
        ]
    )
    rows.extend(
        f"- {label(name)} · {scores[name]} "
        f"({churn[name]} commits x {complexity[name]} complexity)"
        for name in hotspots
    )
    if not hotspots:
        rows.append("No source files changed.")
    sys.stdout.write("\n".join([*rows, ""]))


if __name__ == "__main__":
    main(sys.argv[1:])
