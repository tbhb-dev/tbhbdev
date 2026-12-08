"""Replay recorded pickup picks against the snapshot and report differences."""

import argparse
import json
from pathlib import Path
from typing import cast

from tbhbdev.content import issue_pickup
lazy from tbhbdev.content_model import Json

MIN_PICKS = 50


def _by_id(report: Json) -> dict[str, Json]:
    return {str(row["id"]): row for row in cast("list[Json]", report["issues"])}


def differences(recorded: Json, replayed: Json) -> list[str]:
    """List every pick, plan or reason that the two reports do not share."""
    before, after = _by_id(recorded), _by_id(replayed)
    found = [
        f"{key}: missing from {side}"
        for side, a, b in (("replay", before, after), ("record", after, before))
        for key in a
        if key not in b
    ]
    for key in before.keys() & after.keys():
        found.extend(
            f"{key}: {field} {before[key][field]!r} != {after[key][field]!r}"
            for field in ("selected_plan", "reasons")
            if before[key][field] != after[key][field]
        )
    if recorded["selected"] != replayed["selected"]:
        found.append(f"selected {recorded['selected']!r} != {replayed['selected']!r}")
    return sorted(found)


def main(argv: list[str], prog: str) -> int:
    """Print the replay result; exit 2 when the readers differ or a pick is short."""
    parser = argparse.ArgumentParser(
        prog=f"{prog} replay",
        description="Replay a recorded pickup report against the issue snapshot.",
    )
    parser.add_argument("context", type=Path, help="Plan owner JSON export.")
    parser.add_argument("recorded", type=Path, help="Saved pickup output to replay.")
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO", required=True)
    parser.add_argument("--min-picks", type=int, default=MIN_PICKS)
    args = parser.parse_args(argv)
    recorded = cast("Json", json.loads(args.recorded.read_text(encoding="utf-8")))
    options = argparse.Namespace(
        context=args.context,
        repo=args.repo,
        snapshot=True,
        plan=None,
        parent=None,
        blocker=None,
    )
    replayed = issue_pickup.decide(options)
    problems = cast("list[str]", replayed["problems"])
    picks = len(_by_id(recorded))
    if picks < args.min_picks:
        problems.append(f"only {picks} picks recorded; need {args.min_picks}")
    found: list[str] = [] if problems else differences(recorded, replayed)
    print(json.dumps({"picks": picks, "differences": found, "problems": problems}))
    return 2 if found or problems else 0
