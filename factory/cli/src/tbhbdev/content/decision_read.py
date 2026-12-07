"""CLI flags and snapshot-backed handlers for Decision read commands."""

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev import adr_decision
from tbhbdev.adr_decision import (
    MAX_PRECEDENT_MATCHES,
    DecisionContext,
    evaluate_decision,
)
from tbhbdev.content import issue_read
from tbhbdev.content import issues as content
from tbhbdev.content.issue_snapshot import IssueSnapshotStore, SnapshotScope

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Mapping, Sequence
    from datetime import date


def _follow_ruling(
    start_id: str,
    lookup: Mapping[str, tuple[Mapping[str, object], dict[str, object]]],
    as_of_date: date,
    ctx: DecisionContext,
) -> dict[str, object]:
    current_id = start_id
    superseded_from: list[str] = []
    visited = {start_id}
    while True:
        evaluated = evaluate_decision(lookup[current_id][0], index=lookup, context=ctx)
        if evaluated["validity"] != "superseded":
            break
        v_links = cast("dict[str, list[str]]", evaluated["visible_links"])
        next_id = next(
            (
                t
                for t in v_links["superseded_by"]
                if t not in visited
                and adr_decision.target_active_on(lookup[t], as_of_date)
            ),
            None,
        )
        if next_id is None:
            break
        superseded_from.append(current_id)
        visited.add(next_id)
        current_id = next_id
    if superseded_from:
        evaluated["superseded_from"] = superseded_from
    v_links = cast("dict[str, list[str]]", evaluated["visible_links"])
    amendments = [
        evaluate_decision(lookup[a_id][0], index=lookup, context=ctx)
        for a_id in v_links["amended_by"]
        if a_id in lookup and adr_decision.target_active_on(lookup[a_id], as_of_date)
    ]
    if amendments:
        evaluated["amendments"] = amendments
    return evaluated


def _unique_decisions(
    rows: Sequence[Mapping[str, object]],
) -> list[tuple[str, Mapping[str, object], dict[str, object]]]:
    seen_ids: set[str] = set()
    unique_rows: list[tuple[str, Mapping[str, object], dict[str, object]]] = []
    for row in rows:
        if not adr_decision.is_decision_row(row):
            continue
        fields = adr_decision.extract_fields(row)
        did = adr_decision.decision_id(row, fields)
        if did and did not in seen_ids:
            seen_ids.add(did)
            unique_rows.append((did, row, fields))
    return unique_rows


def _resolve_match(
    key: str,
    lookup: Mapping[str, tuple[Mapping[str, object], dict[str, object]]],
    query_scope: tuple[str, ...],
    ctx: DecisionContext,
) -> dict[str, object] | None:
    row, fields = lookup[key]
    if not adr_decision.scopes_overlap(
        adr_decision.string_tuple(fields.get("scope")), query_scope
    ):
        return None
    initial = evaluate_decision(row, index=lookup, context=ctx)
    if initial["validity"] in {
        "not_yet_in_force",
        "proposed",
        "revoked",
        "rejected",
        "deprecated",
    }:
        return None
    return _follow_ruling(key, lookup, adr_decision.parse_query_date(ctx.as_of), ctx)


def _collect_matches(
    candidate_keys: Sequence[str],
    lookup: Mapping[str, tuple[Mapping[str, object], dict[str, object]]],
    query_scope: tuple[str, ...],
    ctx: DecisionContext,
    cap: int,
) -> tuple[list[dict[str, object]], list[str]]:
    matches: list[dict[str, object]] = []
    emitted: set[str] = set()
    problems = list(ctx.problems)
    for key in candidate_keys:
        if len(matches) >= cap:
            break
        resolved = _resolve_match(key, lookup, query_scope, ctx)
        if resolved is None or str(resolved["id"]) in emitted:
            continue
        rid = str(resolved["id"])
        emitted.add(rid)
        problems.extend(
            f"{rid}: missing or inaccessible endpoint {m}"
            for m in cast("list[str]", resolved["missing_endpoints"])
        )
        matches.append(resolved)
    return matches, problems


def search_decisions(
    rows: Sequence[Mapping[str, object]],
    *,
    query: str | None = None,
    scope: Sequence[str] = (),
    context: DecisionContext | None = None,
    limit: int = MAX_PRECEDENT_MATCHES,
) -> dict[str, object]:
    """Search Decisions with SQLite FTS5, scope overlap, and successor resolution."""
    ctx = context or DecisionContext()
    as_of_date = adr_decision.parse_query_date(ctx.as_of)
    query_scope = tuple(s.strip() for s in scope if s.strip())
    lookup = adr_decision.index_decisions(rows)
    unique_rows = _unique_decisions(rows)
    candidate_keys = (
        adr_decision.fts_match_keys(unique_rows, query.strip())
        if query and query.strip()
        else [k for k, _, _ in unique_rows]
    )
    cap = min(max(limit, 1), MAX_PRECEDENT_MATCHES)
    matches, all_problems = _collect_matches(
        candidate_keys, lookup, query_scope, ctx, cap
    )

    payload: dict[str, object] = {
        "schema_version": 1,
        "complete": ctx.complete and not all_problems,
        "problems": all_problems,
        "index_age": ctx.index_age,
        "date": as_of_date.isoformat(),
        "scope": list(query_scope),
        "query": query,
        "count": len(matches),
        "matches": matches,
        "status": "ok" if matches else "no_matches",
    }
    if not matches:
        payload["message"] = "no matching decisions"
    return payload


def format_decision_text(decision: Mapping[str, object]) -> str:
    """Render a human-readable summary line for a Decision."""
    return (
        f"{decision['id']}\t{decision.get('address') or '-'}\t"
        f"state={decision['issue_state']}\tvalidity={decision['validity']}\t"
        f"duty={decision['actual_duty']}\tauthority={decision['authority']}\t"
        f"{decision.get('title') or ''}"
    )


def positive_int(raw: str) -> int:
    if (value := int(raw)) < 1:
        msg = f"expected >= 1, got {raw!r}"
        raise ValueError(msg)
    return value


def _cursor(raw: str) -> int | str:
    if raw.startswith("snap:"):
        return raw
    if (value := int(raw)) < 0:
        msg = f"expected >= 0, got {raw!r}"
        raise ValueError(msg)
    return value


def non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise ValueError(msg)
    return raw


def add_flags(
    add: Callable[..., argparse.ArgumentParser],
    readers: tuple[
        argparse.ArgumentParser, argparse.ArgumentParser, argparse.ArgumentParser
    ],
) -> None:
    """Register Decision read flags and the search subcommand."""
    listing, show, view = readers
    show.add_argument("--repo", action="append", metavar="OWNER/REPO")
    search = add("search", help="Search Decision precedent.")
    search.add_argument("query", nargs="?", type=non_blank, default=None)
    search.add_argument("--repo", action="append", metavar="OWNER/REPO")
    search.add_argument("--scope", action="append", type=non_blank)
    search.add_argument("--type", type=non_blank, default="Decision")
    for reader in (listing, show, search):
        reader.add_argument("--json", action="store_true")
        issue_read.add_freshness_flags(reader)
        reader.add_argument("--limit", type=positive_int, default=None)
        reader.add_argument("--cursor", type=_cursor, default=0)
    for parser in (listing, show, view, search):
        parser.add_argument(
            "--date", type=non_blank, default=None, metavar="YYYY-MM-DD"
        )
        parser.add_argument("--history", action="store_true")


def _load_snapshot_rows(repos: list[str]) -> tuple[list[dict[str, object]], float]:
    db_path = Path(
        os.environ.get("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3"
    )
    credential = os.environ.get("TBHBDEV_SNAPSHOT_CREDENTIAL") or "default"
    scope_repos = tuple(r.casefold() for r in repos) if repos else ("tbhb-dev/tbhbdev",)
    store = IssueSnapshotStore(db_path, SnapshotScope(credential, scope_repos))
    snap_result = store.run_snapshot(offline=True)
    rows = snap_result.rows["issue"]
    if repos:
        allowed = {r.casefold() for r in repos}
        rows = [row for row in rows if str(row.get("repo", "")).casefold() in allowed]
    return rows, snap_result.age_seconds


def _run_search(
    args: argparse.Namespace,
    load_store: Callable[[], dict[str, object]],
) -> str:
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
    if os.environ.get("TBHBDEV_ISSUE_SNAPSHOT") or args.snapshot or args.offline:
        rows, index_age = _load_snapshot_rows(args.repo or [])
    else:
        rows = cast("list[dict[str, object]]", load_store()["issues"])
        index_age = None
    limit = args.limit if args.limit is not None else MAX_PRECEDENT_MATCHES
    result = search_decisions(
        rows,
        query=args.query,
        scope=args.scope or (),
        context=DecisionContext(
            as_of=args.date,
            index_age=index_age,
            include_history=args.history,
        ),
        limit=limit,
    )
    if args.json:
        return json.dumps(result)
    matches = cast("list[dict[str, object]]", result["matches"])
    if not matches:
        return str(result.get("message") or "(no matching decisions)")
    return "\n".join(format_decision_text(m) for m in matches)


def _format_row(row: dict[str, object]) -> str:
    if "decision" in row:
        return format_decision_text(cast("dict[str, object]", row["decision"]))
    return f"{row.get('id')}\t{row.get('address')}\t{row.get('title')}"


def _matches_ref(row: Mapping[str, object], key: str) -> bool:
    if key in {
        str(row.get("address", "")).casefold(),
        str(row.get("id", "")).casefold(),
    }:
        return True
    fields = row.get("fields")
    return (
        isinstance(fields, dict)
        and key == str(cast("dict[str, object]", fields).get("id", "")).casefold()
    )


def _run_view(
    args: argparse.Namespace,
    rows: list[dict[str, object]],
    lookup: Mapping[str, tuple[Mapping[str, object], dict[str, object]]],
    ctx: DecisionContext,
) -> str:
    found = next((r for r in rows if _matches_ref(r, args.ref.casefold())), None)
    if found is None:
        msg = f"issue {args.ref} not found"
        raise content.Refused(msg)
    enriched = (
        {**found, "decision": evaluate_decision(found, index=lookup, context=ctx)}
        if adr_decision.is_decision_row(found)
        else dict(found)
    )
    if not args.json:
        return _format_row(enriched)
    return json.dumps(
        {
            "schema_version": 1,
            "complete": True,
            "problems": [],
            "index_age": ctx.index_age,
            "issue": enriched,
        }
    )


def _run_list(
    args: argparse.Namespace,
    rows: list[dict[str, object]],
    lookup: Mapping[str, tuple[Mapping[str, object], dict[str, object]]],
    ctx: DecisionContext,
) -> str:
    enriched_rows = [
        {**r, "decision": evaluate_decision(r, index=lookup, context=ctx)}
        if adr_decision.is_decision_row(r)
        else dict(r)
        for r in rows
    ]
    offset = cast("int", args.cursor)
    end = offset + args.limit if args.limit is not None else len(enriched_rows)
    page, nxt = enriched_rows[offset:end], end if end < len(enriched_rows) else None
    if not args.json:
        return "\n".join(_format_row(r) for r in page) or "(no issues)"
    return json.dumps(
        {
            "schema_version": 1,
            "complete": True,
            "problems": [],
            "index_age": ctx.index_age,
            "issues": page,
            "next_cursor": nxt,
        }
    )


def _run_view_or_list(args: argparse.Namespace) -> str | None:
    if (
        args.verb not in {"view", "list"}
        or not (
            (args.offline or args.snapshot) and os.environ.get("TBHBDEV_ISSUE_SNAPSHOT")
        )
        or getattr(args, "include", None)
        or isinstance(getattr(args, "cursor", 0), str)
    ):
        return None
    repos = list(getattr(args, "repo", None) or [])
    if (
        args.verb == "view"
        and not repos
        and (ref := issue_read.qualified_ref(args.ref))
    ):
        repos = [f"{ref.owner}/{ref.repo}"]
    rows, index_age = _load_snapshot_rows(repos)
    if not any(adr_decision.is_decision_row(row) for row in rows):
        return None
    lookup = adr_decision.index_decisions(rows)
    ctx = adr_decision.DecisionContext(
        as_of=args.date, index_age=index_age, include_history=args.history
    )
    if args.verb == "view":
        return _run_view(args, rows, lookup, ctx)
    return _run_list(args, rows, lookup, ctx)


def _run_show(args: argparse.Namespace) -> str | None:
    if not (
        args.verb == "show"
        and (args.offline or args.snapshot)
        and os.environ.get("TBHBDEV_ISSUE_SNAPSHOT")
    ):
        return None
    if args.fresh:
        msg = "live issue source is unavailable"
        raise RuntimeError(msg)
    rows, index_age = _load_snapshot_rows(getattr(args, "repo", None) or [])
    lookup = adr_decision.index_decisions(rows)
    if args.id in lookup:
        row, _ = lookup[args.id]
        ctx = adr_decision.DecisionContext(
            as_of=args.date, index_age=index_age, include_history=args.history
        )
        evaluated = evaluate_decision(row, index=lookup, context=ctx)
        return json.dumps(evaluated) if args.json else format_decision_text(evaluated)
    for item in rows:
        if item.get("id") == args.id:
            out = f"{item.get('id')}: {item.get('title')} [{item.get('state')}]"
            return json.dumps(item) if args.json else out
    msg = f"issue {args.id} not found"
    raise content.Refused(msg)


def run_if_requested(
    args: argparse.Namespace,
    load_store: Callable[[], dict[str, object]],
) -> int | None:
    """Handle Decision search or snapshot-backed Decision show/view/list."""
    if args.verb == "search":
        print(_run_search(args, load_store))
        return 0
    if (out := _run_show(args)) is not None:
        print(out)
        return 0
    if (out := _run_view_or_list(args)) is not None:
        print(out)
        return 0
    return None
