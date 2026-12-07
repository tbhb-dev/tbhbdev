# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words hotspot hotspots
"""Rank cross-package change coupling and churn-times-complexity hotspots."""

import ast
import re
import subprocess  # nosec B404
from collections import Counter
from itertools import combinations
from pathlib import Path
from typing import NamedTuple, TypedDict

from comparison import label

MAX_COMMIT_FILES = 50
DEFAULT_LIMIT = 20

_GO_NOISE = re.compile(r"//[^\n]*|/\*[\s\S]*?\*/|`[^`]*`|\"(?:\\.|[^\"\\])*\"")
_GO_BRANCH = re.compile(r"\b(?:if|else|for|switch|select|case)\b|&&|\|\|")
_BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.IfExp,
    ast.Assert,
    ast.match_case,
)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class CouplingEntry(NamedTuple):
    file_a: str
    file_b: str
    co_changes: int


class HotspotEntry(NamedTuple):
    file: str
    churn: int
    complexity: int
    score: int


class HistoryReport(TypedDict):
    coupling: list[CouplingEntry]
    hotspots: list[HotspotEntry]


def commit_files(root: Path) -> list[list[str]]:
    """Return sorted unique existing relative file paths per commit in root."""
    result = subprocess.run(  # nosec B603, B607
        ["git", "log", "--relative", "--format=%x00", "--name-only", "--", "."],  # noqa: S607
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    commits: list[list[str]] = []
    for chunk in result.stdout.split("\x00"):
        files = sorted(
            {
                line.strip()
                for line in chunk.splitlines()
                if line.strip() and (root / line.strip()).is_file()
            }
        )
        if files:
            commits.append(files)
    return commits


def _node_branches(node: ast.AST) -> int:
    if isinstance(node, _BRANCH_NODES):
        return 1
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, _COMPREHENSIONS):
        return sum(len(gen.ifs) for gen in node.generators)
    return 0


def python_complexity(text: str) -> int:
    """Compute cyclomatic complexity for Python source text."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return max(1, len(text.splitlines()))
    return 1 + sum(_node_branches(node) for node in ast.walk(tree))


def go_complexity(text: str) -> int:
    """Estimate cyclomatic complexity for Go source text."""
    cleaned = _GO_NOISE.sub(" ", text)
    return 1 + len(_GO_BRANCH.findall(cleaned))


def file_complexity(path: Path) -> int:
    """Measure complexity for a source file based on its language."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".py":
        return python_complexity(text)
    if path.suffix == ".go":
        return go_complexity(text)
    return max(1, len(text.splitlines()))


def analyze_history(root: Path) -> HistoryReport:
    """Compute cross-package change coupling and churn-times-complexity hotspots."""
    churn: Counter[str] = Counter()
    coupling: Counter[tuple[str, str]] = Counter()
    for files in commit_files(root):
        churn.update(files)
        if len(files) > MAX_COMMIT_FILES:
            continue
        for file_a, file_b in combinations(files, 2):
            if Path(file_a).parent != Path(file_b).parent:
                coupling[(file_a, file_b)] += 1

    coupling_rows: list[CouplingEntry] = [
        CouplingEntry(file_a=file_a, file_b=file_b, co_changes=count)
        for (file_a, file_b), count in sorted(
            coupling.items(), key=lambda item: (-item[1], item[0][0], item[0][1])
        )
    ]
    hotspot_rows: list[HotspotEntry] = []
    for rel, count in churn.items():
        complexity = file_complexity(root / rel)
        hotspot_rows.append(
            HotspotEntry(
                file=rel,
                churn=count,
                complexity=complexity,
                score=count * complexity,
            )
        )
    hotspot_rows.sort(
        key=lambda row: (-row.score, -row.churn, -row.complexity, row.file)
    )
    return {"coupling": coupling_rows, "hotspots": hotspot_rows}


def format_history(report: HistoryReport, limit: int = DEFAULT_LIMIT) -> str:
    """Format change coupling and hotspot rankings as Markdown."""
    lines = ["# Design history report", "", "## Change coupling", ""]
    coupling = report["coupling"][:limit]
    if coupling:
        lines.extend(
            (
                "| File A | File B | Co-changes |",
                "| --- | --- | ---: |",
                *(
                    f"| {label(row.file_a)} | {label(row.file_b)} | {row.co_changes} |"
                    for row in coupling
                ),
            )
        )
    else:
        lines.append("No cross-package co-changes found.")

    lines.extend(("", "## Hotspots", ""))
    hotspots = report["hotspots"][:limit]
    if hotspots:
        lines.extend(
            (
                "| File | Churn | Complexity | Score |",
                "| --- | ---: | ---: | ---: |",
                *(
                    f"| {label(row.file)} | {row.churn}"
                    f" | {row.complexity} | {row.score} |"
                    for row in hotspots
                ),
            )
        )
    else:
        lines.append("No files found.")
    return "\n".join(lines) + "\n"
