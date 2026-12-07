# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words hotspots


from collections import Counter
from itertools import combinations

TOP = 20
# A commit touching more files than this is a bulk change, not a coupling.
MAX_FILES = 50


def commits(log: str) -> list[list[str]]:
    """Split `git log --name-only --format=%x00` output into file lists."""
    return [
        sorted({line for line in chunk.splitlines() if line})
        for chunk in log.split("\0")
    ]


def coupled_pairs(changes: list[list[str]]) -> list[tuple[tuple[str, str], int]]:
    pairs = Counter(
        pair
        for files in changes
        if len(files) <= MAX_FILES
        for pair in combinations(files, 2)
    )
    return sorted(pairs.items(), key=lambda item: (-item[1], item[0]))


def hotspots(
    changes: list[list[str]], complexity: dict[str, int]
) -> list[tuple[str, int, int]]:
    """Rank files by churn (commits touching them) times complexity."""
    churn = Counter(name for files in changes for name in files if name in complexity)
    scored = [(name, count, complexity[name]) for name, count in churn.items()]
    return sorted(scored, key=lambda item: (-item[1] * item[2], item[0]))


def ranking(changes: list[list[str]], complexity: dict[str, int]) -> str:
    result = [
        "# Change coupling and hotspots (advisory)",
        "",
        "## Files changed together",
        "",
        "| File | File | Commits |",
        "| --- | --- | ---: |",
        *(
            f"| `{a}` | `{b}` | {count} |"
            for (a, b), count in coupled_pairs(changes)[:TOP]
        ),
        "",
        "## Hotspots",
        "",
        "| File | Churn | Lines | Score |",
        "| --- | ---: | ---: | ---: |",
        *(
            f"| `{name}` | {churn} | {size} | {churn * size} |"
            for name, churn, size in hotspots(changes, complexity)[:TOP]
        ),
    ]
    return "\n".join(result) + "\n"
