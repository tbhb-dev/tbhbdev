"""Compare loop and workflow evidence without changing any weight or target."""

from typing import TYPE_CHECKING

from tbhbdev.cutover.evidence import SOURCES

if TYPE_CHECKING:
    from tbhbdev.cutover.evidence import Ended, Evidence, Extract
    from tbhbdev.support.json import JSON

WINDOW = 86400
ADMISSIONS = 10
REPLAYS = 2
PASSES = ("admitted", "reviewed", "checked", "merged", "ended")

Pair = tuple["Extract", "Extract"]


def pairs(extracts: tuple[Extract, ...]) -> tuple[list[Pair], list[str], int]:
    """Pair loop and workflow extracts that share a full merge key within a day.

    Return the pairs, the keys only one source has, and how many shared keys
    fall more than 24 hours apart. The first extract of a key wins.
    """
    seen: dict[str, dict[tuple[str, str, str, str], Extract]] = {s: {} for s in SOURCES}
    for item in extracts:
        seen[item.source].setdefault(item.key, item)
    loop, workflow = (seen[s] for s in SOURCES)
    shared = [(loop[k], workflow[k]) for k in sorted(loop.keys() & workflow.keys())]
    close = [p for p in shared if abs(p[0].at - p[1].at) <= WINDOW]
    lonely = sorted("#".join(k) for k in loop.keys() ^ workflow.keys())
    return close, lonely, len(shared) - len(close)


def replay(matched: list[Pair], ended: dict[str, Ended]) -> list[JSON]:
    """Run the first ten admissions through five joint passes.

    A pass holds only when both sources have its link, and one missing link
    withholds the admission's credit. The `ended` pass also needs a `pr_ended`
    receipt for the run of each source, so a claimed end without one fails.
    """
    rows: list[JSON] = []
    ordered = sorted(matched, key=lambda p: (p[0].at, p[0].key))
    for loop, workflow in ordered[:ADMISSIONS]:
        linked = loop.links & workflow.links
        if loop.run not in ended or workflow.run not in ended:
            linked -= {"ended"}
        missing = [n for n in PASSES if n not in linked]
        key = "#".join(loop.key)
        rows.append({"key": key, "credit": int(not missing), "missing": missing})
    return rows


def report(evidence: Evidence) -> JSON:
    """Build the comparison; the same evidence always gives the same report."""
    matched, lonely, late = pairs(evidence.extracts)
    runs = [replay(matched, evidence.ended) for _ in range(REPLAYS)]
    return {
        "duplicates": dict(sorted(evidence.duplicates.items())),
        "merge_keys": {
            "matched": len(matched),
            "one_source_only": lonely,
            "outside_24h": late,
        },
        "replay": {
            "admissions": runs[0],
            "identical": runs[0] == runs[1],
            "passes": list(PASSES),
            "runs": REPLAYS,
        },
    }
