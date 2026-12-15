"""Compare loop and workflow evidence without changing any weight or target."""

import math
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tbhbdev.cutover.evidence import SOURCES

if TYPE_CHECKING:
    from tbhbdev.cutover.evidence import Ended, Evidence, Extract
    from tbhbdev.support.json import JSON

DAY = 86400
WINDOW = DAY
ESCAPE_DAYS = 14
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
    matched = [(loop[k], workflow[k]) for k in sorted(loop.keys() & workflow.keys())]
    close = [p for p in matched if abs(p[0].at - p[1].at) <= WINDOW]
    lonely = sorted("#".join(k) for k in loop.keys() ^ workflow.keys())
    return close, lonely, len(matched) - len(close)


def replay(matched: list[Pair]) -> list[JSON]:
    """Run the first ten admissions through five joint passes.

    A pass holds only when both sources have its link, and one missing link
    withholds the admission's credit.
    """
    rows: list[JSON] = []
    for loop, workflow in sorted(matched, key=lambda p: (p[0].at, p[0].key))[
        :ADMISSIONS
    ]:
        missing = [n for n in PASSES if n not in loop.links & workflow.links]
        rows.append(
            {"key": "#".join(loop.key), "credit": int(not missing), "missing": missing}
        )
    return rows


def _escaped(done: Ended | None, newest: int) -> bool | None:
    """Whether a merge escaped by day 14, or None while that is unknown."""
    if done is None or not done.merged:
        return None
    if done.escaped_at is not None:
        return done.escaped_at - done.at <= ESCAPE_DAYS * DAY
    return False if newest - done.at >= ESCAPE_DAYS * DAY else None


def _z(escapes: list[tuple[int, int]]) -> float | None:
    (a, n), (b, m) = escapes
    pooled = (a + b) / (n + m) if n + m else 0.0
    spread = math.sqrt(pooled * (1 - pooled) * (1 / n + 1 / m)) if n and m else 0.0
    return round((a / n - b / m) / spread, 6) if spread else None


def report(evidence: Evidence) -> JSON:
    """Build the whole comparison; the same evidence always gives the same report."""
    matched, lonely, late = pairs(evidence.extracts)
    newest = max((e.at for e in evidence.extracts), default=0)
    outcomes = {
        s: [
            (side, _escaped(evidence.ended.get(side.run), newest))
            for side in (p[i] for p in matched)
        ]
        for i, s in enumerate(SOURCES)
    }
    escapes: dict[str, dict[str, int]] = {}
    calibration: dict[str, JSON] = {}
    exposure: dict[str, float] = {}
    for name, rows in outcomes.items():
        known = [(e, bad) for e, bad in rows if bad is not None]
        escapes[name] = {"merged": len(known), "escaped": sum(bad for _, bad in known)}
        scored = [(e.predicted, not bad) for e, bad in known if e.predicted is not None]
        calibration[name] = {
            "n": len(scored),
            "mean_predicted": round(sum(p for p, _ in scored) / len(scored), 6)
            if scored
            else None,
            "observed_clean": round(sum(c for _, c in scored) / len(scored), 6)
            if scored
            else None,
            "brier": round(sum((p - c) ** 2 for p, c in scored) / len(scored), 6)
            if scored
            else None,
        }
        exposure[name] = round(sum(e.exposure for e, _ in rows), 6)
    trends: dict[str, dict[str, int]] = {s: {} for s in SOURCES}
    for item in evidence.extracts:
        day = datetime.fromtimestamp(item.at, UTC).date().isoformat()
        trends[item.source][day] = trends[item.source].get(day, 0) + item.guards
    runs = [replay(matched) for _ in range(REPLAYS)]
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
        "escapes_day_14": {
            **escapes,
            "z": _z([(escapes[s]["escaped"], escapes[s]["merged"]) for s in SOURCES]),
        },
        "matched_exposure": exposure,
        "calibration": calibration,
        "guard_trends": {s: dict(sorted(t.items())) for s, t in trends.items()},
        "unknowns": {
            "without_pr_ended": sum(
                i.run not in evidence.ended for i in evidence.extracts
            ),
            "escape_not_yet_known": sum(
                b is None for rows in outcomes.values() for _, b in rows
            ),
            "without_prediction": sum(i.predicted is None for p in matched for i in p),
        },
    }
