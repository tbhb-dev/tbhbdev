"""Read the Decision issue contract from a GitHub issue response."""

import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Self, cast

from tbhbdev.content_model import Json, Refused

ADR_LABEL = "adr"
DECISION_TYPE = "Decision"
# Organization fields exist outside the issue response and supply no record text.
DECIDER_FIELD = "Decider"
REVERSIBILITY_FIELD = "Reversibility"
ADR_LINK_KEY = "adrLink"
QUESTION = "Question"
OPTIONS = "Options"
RECOMMENDATION = "Recommendation"
UNDO = "Undo"

MAX_PRECEDENT_MATCHES = 10
OPERATOR_BASES = frozenset(
    {
        "operator_decision",
        "operator_channel",
        "pre_authorization",
        "reserved_matter",
        "constitution",
    }
)
RELAY_BASES = frozenset(
    {
        "relay",
        "relayed",
        "quoted",
        "quote",
        "agent_relay",
        "forwarded",
        "issue_text",
        "pr_text",
        "message",
    }
)
NON_OPERATOR_BASES = frozenset(
    {
        "assigned_task",
        "role_definition",
        "recorded_decision",
        "silence_of_rules",
        "pre_authorization",
        "delegated",
    }
)

_PULL_URL = r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/pull/[1-9][0-9]*"
_LINK_LINE = re.compile(rf"^{ADR_LINK_KEY}:[ \t]*({_PULL_URL})[ \t]*$", re.MULTILINE)
_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.MULTILINE)
_OPTION = re.compile(r"^[ \t]*([1-9][0-9]*)\.[ \t]+(.+? - .+)$", re.MULTILINE)


def _required(data: Json, name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        message = f"Decision issue is missing required text: {name}"
        raise Refused(message)
    return value


@dataclass(frozen=True)
class Decision:
    title: str
    question: str
    choice: str
    undo: str

    @classmethod
    def parse(cls, issue: Json) -> Self:
        kind = issue.get("type")
        if not isinstance(kind, dict) or kind.get("name") != DECISION_TYPE:
            message = f"issue is not a {DECISION_TYPE}"
            raise Refused(message)
        labels = issue.get("labels")
        if not isinstance(labels, list) or not any(
            isinstance(label, dict) and label.get("name") == ADR_LABEL
            for label in cast("list[object]", labels)  # pragma: no mutate -- Type only.
        ):
            message = f"Decision issue lacks the {ADR_LABEL} label"
            raise Refused(message)
        if _required(issue, "state") == "closed":
            message = "Decision issue is closed"
            raise Refused(message)
        body = _required(issue, "body").replace("\r\n", "\n")
        if _LINK_LINE.search(f"{ADR_LINK_KEY}: {issue.get(ADR_LINK_KEY)}\n{body}"):
            message = "Decision issue already links to a record pull request"
            raise Refused(message)
        parts = _HEADING.split(body)
        sections: Json = dict(zip(parts[1::2], parts[2::2], strict=True))
        options = {
            option[1]: option[2]
            for option in _OPTION.finditer(_required(sections, OPTIONS))
        }
        selected = _required(sections, RECOMMENDATION).strip()
        if selected not in options:
            message = f"{RECOMMENDATION} must name a numbered option"
            raise Refused(message)
        return cls(
            " ".join(_required(issue, "title").split()),
            " ".join(_required(sections, QUESTION).split()),
            " ".join(options[selected].split()),
            " ".join(_required(sections, UNDO).split()),
        )


_ISO_DATE_LEN = 10


@dataclass(frozen=True)
class ReadOptions:
    """Options for evaluating decision records."""

    as_of: date | None = None
    index_age: float | None = None
    include_history: bool = False


def _norm(value: object) -> str:
    return (
        value.strip().casefold().replace("-", "_").replace(" ", "_")
        if isinstance(value, str)
        else ""
    )


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str) or len(value.strip()) < _ISO_DATE_LEN:
        return None
    try:
        return date.fromisoformat(value.strip()[:_ISO_DATE_LEN])
    except ValueError:
        return None


def _as_list(value: object) -> list[str]:
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    if isinstance(value, Sequence):
        return [
            str(i).strip() for i in cast("Sequence[object]", value) if str(i).strip()
        ]
    return []


def _fields_of(row: Mapping[str, object]) -> Mapping[str, object]:
    f = row.get("fields")
    return cast("Mapping[str, object]", f) if isinstance(f, Mapping) else {}


def _field_or_row(
    row: Mapping[str, object], fields: Mapping[str, object], *keys: str
) -> object:
    return next(
        (fields[k] for k in keys if k in fields),
        next((row[k] for k in keys if k in row), None),
    )


def is_decision_row(row: Mapping[str, object]) -> bool:
    """Return whether a snapshot or store row represents a Decision issue."""
    kind = row.get("type")
    if kind == DECISION_TYPE or (
        isinstance(kind, Mapping) and kind.get("name") == DECISION_TYPE
    ):
        return True
    labels = row.get("labels")
    if isinstance(labels, Sequence) and not isinstance(labels, str):
        for label in cast("Sequence[object]", labels):
            name = (
                cast("Mapping[str, object]", label).get("name")
                if isinstance(label, Mapping)
                else label
            )
            if name in {ADR_LABEL, "decision"}:
                return True
    return any(
        k in _fields_of(row) for k in (DECIDER_FIELD, "Basis", "basis", "superseded_by")
    )


def _row_key(row: Mapping[str, object]) -> str:
    return str(row.get("address") or row.get("id") or "")


def _is_effective_at(row: Mapping[str, object], on: date) -> bool:
    fields = _fields_of(row)
    start = _parse_date(
        _field_or_row(row, fields, "Decided", "decided", "effective_from")
    )
    end = _parse_date(_field_or_row(row, fields, "Sunset", "sunset", "effective_until"))
    return (start is None or on >= start) and (end is None or on <= end)


def _resolve_validity(
    row: Mapping[str, object],
    fields: Mapping[str, object],
    visible: Mapping[str, Mapping[str, object]],
    superseded_by: list[str],
    on: date,
) -> tuple[str, list[str], date | None]:
    explicit = _norm(_field_or_row(row, fields, "Record status", "validity"))
    start = _parse_date(
        _field_or_row(row, fields, "Decided", "decided", "effective_from")
    )
    end = _parse_date(_field_or_row(row, fields, "Sunset", "sunset", "effective_until"))
    sup_at = _parse_date(_field_or_row(row, fields, "superseded_at", "Superseded at"))
    if explicit in {"revoked", "invalid", "draft"}:
        return explicit, [], start
    if start is not None and on < start:
        return "not_yet_effective", [], start
    if end is not None and on > end:
        return "expired", [], start
    if superseded_by:
        active = (
            on >= sup_at
            if sup_at is not None
            else any(
                _is_effective_at(visible[s], on) for s in superseded_by if s in visible
            )
            if any(s in visible for s in superseded_by)
            else True
        )
        if active:
            missing = [
                t for t in superseded_by if t == "restricted" or t not in visible
            ]
            return "superseded", missing, start
    return "valid", [], start


def _resolve_authority(duty: str, norm_basis: str, missing: list[str]) -> str:
    if missing:
        return "unknown"
    if norm_basis in RELAY_BASES:
        return "search_lead"
    if duty == "operator":
        return "operator" if norm_basis in OPERATOR_BASES else "unknown"
    if duty in {"agent", "reviewer", "coordinator"} and (
        norm_basis in NON_OPERATOR_BASES
    ):
        return duty
    return "unknown"


def _build_history(
    row: Mapping[str, object],
    start: date | None,
    superseded_by: list[str],
    amended_by: list[str],
) -> list[dict[str, object]]:
    hist: list[dict[str, object]] = []
    if start is not None:
        hist.append({"event": "decided", "at": start.isoformat()})
    if superseded_by:
        hist.append({"event": "superseded_by", "targets": superseded_by})
    if amended_by:
        hist.append({"event": "amended_by", "targets": amended_by})
    comments = row.get("comments")
    if isinstance(comments, Sequence) and not isinstance(comments, str):
        hist.extend(
            {"event": "comment", "at": c.get("updatedAt"), "body": c.get("body")}
            for c in cast("Sequence[object]", comments)
            if isinstance(c, Mapping)
        )
    return hist


def evaluate_decision(
    row: Mapping[str, object],
    visible: Mapping[str, Mapping[str, object]],
    options: ReadOptions | None = None,
) -> dict[str, object]:
    """Evaluate actual duty, basis, validity, authority, and links for a Decision."""
    opts = options or ReadOptions()
    on = opts.as_of or datetime.now(UTC).date()
    fields = _fields_of(row)
    duty = (
        _norm(_field_or_row(row, fields, DECIDER_FIELD, "duty", "actual_duty"))
        or "unknown"
    )
    basis = str(
        _field_or_row(row, fields, "Basis", "basis", "authority_basis") or ""
    ).strip()
    scope = _as_list(_field_or_row(row, fields, "Scope", "scope"))

    graph_raw = row.get("graph") or row.get("relations")
    graph = (
        cast("Mapping[str, object]", graph_raw)
        if isinstance(graph_raw, Mapping)
        else {}
    )
    missing: list[str] = []
    parent = graph.get("parent")
    has_parent = isinstance(parent, str) and bool(parent)
    if has_parent and (parent == "restricted" or parent not in visible):
        missing.append(parent)
    links: dict[str, object] = {
        "parent": parent
        if has_parent and parent != "restricted" and parent in visible
        else None
    }
    for k in ("sub_issues", "blocked_by"):
        items = _as_list(graph.get(k))
        missing.extend(i for i in items if i == "restricted" or i not in visible)
        links[k] = [i for i in items if i != "restricted" and i in visible]

    superseded_by = _as_list(
        _field_or_row(row, fields, "superseded_by", "Superseded by")
    )
    amends = _as_list(_field_or_row(row, fields, "amends", "Amends"))
    amended_by = _as_list(_field_or_row(row, fields, "amended_by", "Amended by"))
    missing.extend(
        t for t in (*amends, *amended_by) if t == "restricted" or t not in visible
    )

    validity, sup_missing, start = _resolve_validity(
        row, fields, visible, superseded_by, on
    )
    missing_unique = list(dict.fromkeys([*missing, *sup_missing]))
    visible_links = {
        **links,
        "superseded_by": [s for s in superseded_by if s in visible],
        "amends": [s for s in amends if s in visible],
        "amended_by": [s for s in amended_by if s in visible],
    }
    result: dict[str, object] = dict(row) | {
        "actual_duty": duty,
        "authority": _resolve_authority(duty, _norm(basis), missing_unique),
        "basis": basis,
        "validity": validity,
        "issue_state": str(row.get("state") or "unknown").lower(),
        "scope": scope,
        "visible_links": visible_links,
        "missing_endpoints": missing_unique,
        "index_age": opts.index_age,
    }
    if opts.include_history:
        result["history"] = _build_history(row, start, superseded_by, amended_by)
    return result


def search_decisions(
    rows: Sequence[Mapping[str, object]],
    query: str,
    options: ReadOptions | None = None,
) -> list[dict[str, object]]:
    """Search Decision rows using SQLite FTS5 text search."""
    opts = options or ReadOptions()
    decisions = [r for r in rows if is_decision_row(r)]
    visible = {_row_key(r): r for r in rows if _row_key(r)}
    cleaned = " ".join(f'"{t}"' for t in re.findall(r"[A-Za-z0-9_]+", query))
    matched: list[Mapping[str, object]]
    if not cleaned:
        matched = [] if query.strip() else decisions
    else:
        by_key = {_row_key(r): r for r in decisions if _row_key(r)}
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE VIRTUAL TABLE d_fts USING fts5(key UNINDEXED, text)")
            for key, r in by_key.items():
                f, cmts = _fields_of(r), r.get("comments")
                ctext = (
                    " ".join(
                        str(cast("Mapping[str, object]", c).get("body", ""))
                        for c in cast("Sequence[object]", cmts)
                        if isinstance(c, Mapping)
                    )
                    if isinstance(cmts, Sequence) and not isinstance(cmts, str)
                    else ""
                )
                blob = " ".join(
                    [
                        str(r.get("title", "")),
                        str(r.get("body", "")),
                        " ".join(_as_list(f.get("Scope") or f.get("scope"))),
                        str(f.get("Basis") or f.get("basis") or ""),
                        str(f.get(DECIDER_FIELD) or f.get("duty") or ""),
                        ctext,
                    ]
                )
                conn.execute("INSERT INTO d_fts VALUES (?, ?)", (key, blob))
            hits = conn.execute(
                "SELECT key FROM d_fts WHERE d_fts MATCH ? ORDER BY rank", (cleaned,)
            ).fetchall()
        matched = [by_key[h[0]] for h in hits if h[0] in by_key]
    return [evaluate_decision(r, visible, opts) for r in matched]


def _follow_precedent(
    item: dict[str, object],
    visible: Mapping[str, Mapping[str, object]],
    opts: ReadOptions,
    state: tuple[list[dict[str, object]], set[str], set[str]],
) -> None:
    results, seen, visited = state
    key = _row_key(item)
    if not key or key in visited or len(results) >= MAX_PRECEDENT_MATCHES:
        return
    visited.add(key)
    links = cast("Mapping[str, object]", item["visible_links"])
    if item["validity"] == "valid":
        if key not in seen:
            seen.add(key)
            results.append(item)
        for ak in _as_list(links.get("amended_by")):
            if (
                ak in visible
                and len(results) < MAX_PRECEDENT_MATCHES
                and ak not in seen
            ):
                amend = evaluate_decision(visible[ak], visible, opts)
                if amend["validity"] == "valid":
                    seen.add(ak)
                    results.append(amend)
    elif item["validity"] == "superseded":
        succs = _as_list(links.get("superseded_by"))
        if item["missing_endpoints"] or not succs:
            if key not in seen:
                seen.add(key)
                results.append(item)
            return
        for sk in succs:
            if sk in visible:
                _follow_precedent(
                    evaluate_decision(visible[sk], visible, opts), visible, opts, state
                )


def find_precedent(
    rows: Sequence[Mapping[str, object]],
    *,
    query: str = "",
    scope: Sequence[str] = (),
    options: ReadOptions | None = None,
) -> list[dict[str, object]]:
    """Find up to ten active precedent rulings, following successors and amendments."""
    opts = options or ReadOptions()
    visible = {_row_key(r): r for r in rows if _row_key(r)}
    norm_scope = {_norm(s) for s in scope if _norm(s)}
    results: list[dict[str, object]] = []
    seen: set[str] = set()
    for cand in search_decisions(rows, query, opts):
        if len(results) >= MAX_PRECEDENT_MATCHES:
            break
        cand_scope = {_norm(s) for s in cast("list[str]", cand["scope"])}
        if norm_scope and cand_scope and not (norm_scope & cand_scope):
            continue
        _follow_precedent(cand, visible, opts, (results, seen, set()))
    return results[:MAX_PRECEDENT_MATCHES]
