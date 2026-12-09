"""Select GitHub issues using the plan owner's order and watcher history."""

import argparse
import json
import os
import sqlite3
from collections import Counter, defaultdict
from functools import partial
from pathlib import Path, PurePosixPath
from typing import NotRequired, TypedDict, cast
lazy from collections.abc import Iterator

from tbhbdev.content.issue.client import GitHubClient, SubprocessError
from tbhbdev.content.issue.journal import IssueJournal
from tbhbdev.content.issue.link_edges import satisfied
from tbhbdev.content.issue.read import qualified_ref
from tbhbdev.content.issue.read_snapshot import behind_gateway, gateway_checkpoint
from tbhbdev.content.issue.snapshot import IssueSnapshotStore, SnapshotScope
from tbhbdev.content_model import Json, Refused, split_issue_record
from tbhbdev.support.touches import parse_touches

_MAX_SNAPSHOT_AGE = 300
_MIN_PICKS = 50


class _Plan(TypedDict):
    id: str
    active: bool
    priority: int
    slots: int
    issues: list[str]


class _Run(TypedDict):
    issue: str
    plan: str | None
    active: bool
    touches: list[str]
    allow_stack: NotRequired[bool]


def _fields(row: Json) -> Json:
    return cast("Json", row["fields"])


def _parent(row: Json) -> str | None:
    return cast("str | None", cast("Json", row["graph"])["parent"])


def _blockers(row: Json) -> list[str]:
    native = cast("list[str]", cast("Json", row["graph"])["blocked_by"])
    unlinked = cast("list[str]", _fields(row).get("blocked_by_unlinked", []))
    return [*native, *unlinked]


def _paths(touches: list[str]) -> set[PurePosixPath]:
    return {PurePosixPath(path.partition(":")[0]) for path in touches}


class _Pickup:
    def __init__(self, rows: list[Json], context: Json, api: GitHubClient) -> None:
        self.api = api
        self.journal = IssueJournal()
        self.refs = cast("dict[str, str]", context["id_map"]).copy()
        self.rows: dict[str, Json] = {}
        for row in rows:
            address = str(row["address"]).casefold()
            body, record = split_issue_record(str(row["body"]))
            fields = (record or {}) | _fields(row)
            identifier = str(fields.get("ID") or address).casefold()
            if identifier in self.rows:
                msg = f"duplicate issue ID {identifier} in snapshot"
                raise Refused(msg)
            self.rows[identifier] = row | {"body": body, "fields": fields}
            self.refs[address] = identifier
        plans = cast("list[_Plan]", context["plans"])
        self.plans = sorted(plans, key=lambda plan: plan["priority"])
        runs: list[_Run] = cast("list[_Run]", context["watcher_history"])
        history = {self.resolve(run["issue"]): run for run in runs}
        self.active = {key: run for key, run in history.items() if run["active"]}
        self.claims = {key: _paths(run["touches"]) for key, run in self.active.items()}
        self.memberships: defaultdict[str, list[Json]] = defaultdict(list)
        for plan in self.plans:
            for rank, entry in enumerate(plan["issues"], 1):
                membership: Json = {"plan": plan["id"], "rank": rank}
                self.memberships[self.resolve(entry)].append(membership)

    def resolve(self, reference: str) -> str:
        folded = reference.casefold()
        return self.refs.get(reference, self.refs.get(folded, folded)).casefold()

    def unavailable(self) -> list[str]:
        return [
            f"missing access to issue {key}"
            for key in dict.fromkeys([*self.memberships, *self.active])
            if key not in self.rows
        ]

    def prerequisites(self, key: str, stack: str | None) -> str | None:
        seen: set[str] = set()
        ancestor: str | None = key
        while ancestor is not None:
            if ancestor in seen:
                return f"ancestor cycle at {ancestor}"
            seen.add(ancestor)
            row = self.rows.get(ancestor)
            if row is None:
                return f"missing access to ancestor {ancestor}"
            if row["state"] != "open":
                return f"ancestor {ancestor} is closed"
            if self.journal.has_pending_steps(str(row["address"])):
                return f"pending writes for {ancestor}"
            if reason := self.dependencies(row, stack if ancestor == key else None):
                return reason
            parent = _parent(row)
            ancestor = self.resolve(parent) if parent is not None else None
        return None

    def _missing_dependency(self, reference: str, needs: list[str]) -> str | None:
        pr = qualified_ref(reference) if reference in needs else None
        if pr is None:
            return f"missing access to blocker {self.resolve(reference)}"
        try:
            return None if satisfied(self.api, pr) else f"unmerged PR {reference}"
        except OSError, RuntimeError, SubprocessError:
            return f"missing access to PR {reference}"

    def dependencies(self, row: Json, stack: str | None) -> str | None:
        needs = cast("list[str]", _fields(row).get("needs", []))
        for reference in dict.fromkeys([*_blockers(row), *needs]):
            key = self.resolve(reference)
            blocker = self.rows.get(key)
            if blocker is None:
                if reason := self._missing_dependency(reference, needs):
                    return reason
                continue
            if self.journal.has_pending_steps(str(blocker["address"])):
                return f"pending writes for {key}"
            if blocker["state"] != "closed" and key != stack:
                return f"open blocker {key}"
        return None

    def reason(self, key: str) -> str | None:
        row = self.rows[key]
        fields = _fields(row)
        state = row["state"], fields.get("Readiness"), fields.get("Work status")
        reason = "issue already active" if key in self.active else ""
        if reason or not fields.get("ID") or state != ("open", "Ready", "Todo"):
            return reason or "issue needs an ID and must be open, Ready and Todo"
        stack = None
        if target := fields.get("stack_on"):
            stack = self.resolve(str(target))
            run = self.active.get(stack)
            allow_stack = run is not None and run.get("allow_stack")
            if not fields.get("stack_reason") or not allow_stack:
                return f"stack on {stack} is not permitted"
        if reason := self.prerequisites(key, stack):
            return reason
        try:
            paths = _paths(parse_touches(str(row["body"])))
        except ValueError:
            return "missing or invalid Touches"
        for owner, claims in self.claims.items():
            if (
                owner != stack
                and _destination(row) == _destination(self.rows[owner])
                and any(
                    path.is_relative_to(claim) or claim.is_relative_to(path)
                    for claim in claims
                    for path in paths
                )
            ):
                return f"path claim held by {owner}"
        self.claims[key] = paths
        return None

    def _active_entries(self) -> Iterator[tuple[_Plan, str]]:
        for plan in self.plans:
            if plan["active"]:
                for key in dict.fromkeys(map(self.resolve, plan["issues"])):
                    yield plan, key

    def select(self) -> tuple[dict[str, str | None], dict[str, list[str]]]:
        selected: dict[str, str | None] = {}
        reasons: defaultdict[str, list[str]] = defaultdict(list)
        used = Counter(run["plan"] for run in self.active.values())
        planned: set[str] = set()
        for plan, key in self._active_entries():
            plan_id = plan["id"]
            planned.add(key)
            if key in selected:
                continue
            if used[plan_id] >= plan["slots"]:
                reasons[key].append(f"plan {plan_id} has no slots")
            elif reason := self.reason(key):
                reasons[key].append(reason)
            else:
                selected[key] = plan_id
                used[plan_id] += 1
        for key, row in self.rows.items():
            if key in planned:
                continue
            if _fields(row).get("Priority") != "Expedite":
                reasons[key].append("no active plan or Expedite priority")
            elif reason := self.reason(key):
                reasons[key].append(reason)
            else:
                selected[key] = None
        return selected, reasons

    def matches(self, args: argparse.Namespace, key: str, row: Json) -> bool:
        if args.plan and all(m["plan"] != args.plan for m in self.memberships[key]):
            return False
        parent = args.parent
        if parent and self.resolve(_parent(row) or "") != self.resolve(parent):
            return False
        return not args.blocker or self.resolve(args.blocker) in map(
            self.resolve, _blockers(row)
        )


def _destination(row: Json) -> object:
    return _fields(row).get("destination") or row["repo"]


def main(argv: list[str], prog: str) -> int:
    """Print the selected IDs and per-issue membership and refusal reasons."""
    if argv[0] == "replay":
        return replay(argv[1:], prog)
    parser = argparse.ArgumentParser(
        prog=f"{prog} pickup",
        description="Select eligible GitHub issues in plan order and print JSON.",
        epilog="Context keys are id_map (names to issue IDs), plans (id, active,"
        " priority, slots, ordered issues), and watcher_history (issue, plan, active,"
        " touches, optional allow_stack). Lower priority numbers go first. The latest"
        " watcher entry per issue sets slot and path usage. Filters narrow the output.",
    )
    parser.add_argument("context", type=Path, help="Plan owner JSON export.")
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO", required=True)
    parser.add_argument("--snapshot", action="store_true", help="Use cache (max 5 min)")
    _add_selectors(parser)
    result = decide(parser.parse_args(argv[1:]))
    print(json.dumps(result))
    return 2 if result["problems"] else 0


def _add_selectors(
    parser: argparse.ArgumentParser, help_text: str | None = None
) -> None:
    for selector in ("plan", "parent", "blocker"):
        parser.add_argument(f"--{selector}", help=help_text)


def decide(args: argparse.Namespace) -> Json:
    """Read the snapshot, make the picks and return the report."""
    result: Json = {"selected": [], "issues": [], "problems": []}
    try:
        context = cast("Json", json.loads(args.context.read_text(encoding="utf-8")))
        db = os.getenv("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3"
        credential = os.environ.get("TBHBDEV_SNAPSHOT_CREDENTIAL") or "default"
        store = IssueSnapshotStore(db, SnapshotScope(credential, tuple(args.repo)))
        api = GitHubClient()
        gateway = os.environ.get("TBHBDEV_EVENT_GATEWAY")
        snapshot = store.run_snapshot(
            api,
            offline=args.snapshot,
            checkpoint=partial(gateway_checkpoint, gateway) if gateway else None,
        )
        pickup = _Pickup(snapshot.rows["issue"], context, api)
        problems = pickup.unavailable()
        if gateway and args.snapshot and (behind := behind_gateway(store, gateway)):
            problems.append(behind)
        if not 0 <= snapshot.age_seconds <= _MAX_SNAPSHOT_AGE:
            problems.append("stale issue snapshot")
        empty: tuple[dict[str, str | None], dict[str, list[str]]] = ({}, {})
        selected, reasons = empty if problems else pickup.select()
        visible = {
            key: row
            for key, row in pickup.rows.items()
            if pickup.matches(args, key, row)
        }
        result.update(
            selected=[key for key in selected if key in visible],
            issues=[
                {
                    "id": key,
                    "address": row["address"],
                    "memberships": pickup.memberships[key],
                    "selected_plan": selected.get(key),
                    "reasons": []
                    if key in selected
                    else (problems or list(dict.fromkeys(reasons.get(key, [])))),
                }
                for key, row in visible.items()
            ],
            problems=problems,
        )
    except (
        AttributeError,
        LookupError,
        OSError,
        TypeError,
        ValueError,
        Refused,
        sqlite3.Error,
    ) as exc:
        result["problems"] = [f"incomplete pickup input: {exc}"]
    return result


def _by_id(report: Json) -> dict[str, Json]:
    return {str(row["id"]): row for row in cast("list[Json]", report["issues"])}


def _differences(recorded: Json, replayed: Json) -> list[str]:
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


def replay(argv: list[str], prog: str) -> int:
    """Print the replay result; exit 2 when the readers differ or a pick is short."""
    parser = argparse.ArgumentParser(
        prog=f"{prog} replay",
        description="Replay a recorded pickup report against the issue snapshot.",
    )
    parser.add_argument("context", type=Path, help="Plan owner JSON export.")
    parser.add_argument("recorded", type=Path, help="Saved pickup output to replay.")
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO", required=True)
    parser.add_argument("--min-picks", type=int, default=_MIN_PICKS)
    _add_selectors(parser, "The filter the recorded pickup was run with.")
    args = parser.parse_args(argv)
    recorded = cast("Json", json.loads(args.recorded.read_text(encoding="utf-8")))
    options = argparse.Namespace(
        context=args.context,
        repo=args.repo,
        snapshot=True,
        plan=args.plan,
        parent=args.parent,
        blocker=args.blocker,
    )
    replayed = decide(options)
    problems = cast("list[str]", replayed["problems"])
    picks = len(cast("list[str]", recorded["selected"]))
    if picks < args.min_picks:
        problems.append(f"only {picks} picks recorded; need {args.min_picks}")
    found: list[str] = [] if problems else _differences(recorded, replayed)
    print(json.dumps({"picks": picks, "differences": found, "problems": problems}))
    return 2 if found or problems else 0
