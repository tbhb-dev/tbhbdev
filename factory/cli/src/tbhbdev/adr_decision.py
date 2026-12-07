"""Read the Decision issue contract and evaluate precedent from issue snapshots."""

import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Self, cast

from tbhbdev.content_model import Json, Refused, split_issue_record

MAX_PRECEDENT_MATCHES = 10
_FTS_TOKEN = re.compile(r"[A-Za-z0-9_]+")
_LINK_FIELDS = (
    "supersedes",
    "superseded_by",
    "amends",
    "amended_by",
    "resolves",
    "resolved_by",
)
_TERMINAL_INVALID = frozenset({"revoked", "rejected", "deprecated"})
_INACTIVE_STATUSES = _TERMINAL_INVALID | {"proposed"}
_ACTIVE_STATUSES = frozenset({"decided", "active", "amended", "superseded", "resolved"})
_OPERATOR_CHAT = re.compile(r"^operator-chat-([0-9]{4})-([0-9]{2})-([0-9]{2})$")
_OPERATOR_PREFIX = re.compile(r"^operator(?:_basis|-decision)?:(.+)$")
_RELAY_PREFIX = re.compile(r"^(?:relay|quote|quoted|agent):(.+)$", re.IGNORECASE)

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


@dataclass(frozen=True)
class DecisionContext:
    """Evaluation context for Decision queries."""

    as_of: date | str | None = None
    index_age: float | None = None
    complete: bool = True
    problems: Sequence[str] = ()
    include_history: bool = False


def parse_query_date(raw: date | str | None) -> date:
    """Parse an optional ISO date string into a calendar date (default today UTC)."""
    if raw is None:
        return datetime.now(UTC).date()
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError as exc:
        msg = f"invalid decision date {raw!r}"
        raise Refused(msg) from exc


def _parse_optional_date(raw: object) -> date | None:
    if isinstance(raw, str) and raw.strip():
        try:
            return date.fromisoformat(raw.strip()[:10])
        except ValueError:
            return None
    return None


def _is_operator_basis(entry: str) -> bool:
    if match := _OPERATOR_CHAT.fullmatch(entry):
        y, m, d = match.groups()
        return _parse_optional_date(f"{y}-{m}-{d}") is not None
    if match := _OPERATOR_PREFIX.fullmatch(entry):
        return bool(match.group(1).strip())
    return False


def _is_relay(entry: str) -> bool:
    if match := _RELAY_PREFIX.fullmatch(entry):
        return bool(match.group(1).strip())
    return entry.casefold().startswith(("relay-", "agent-relay"))


def string_tuple(raw: object) -> tuple[str, ...]:
    if isinstance(raw, str):
        return (raw.strip(),) if raw.strip() else ()
    if isinstance(raw, (list, tuple)):
        return tuple(
            item.strip()
            for item in cast("Sequence[object]", raw)
            if isinstance(item, str) and item.strip()
        )
    return ()


def extract_fields(row: Mapping[str, object]) -> dict[str, object]:
    merged: dict[str, object] = {}
    if isinstance(body := row.get("body"), str):
        try:
            _, record = split_issue_record(body)
        except TypeError, ValueError:
            record = None
        if isinstance(record, Mapping):
            merged.update(record)
    for key in ("record", "fields"):
        if isinstance(extra := row.get(key), Mapping):
            merged.update(cast("Mapping[str, object]", extra))
    for key in (
        "status",
        "decider",
        "actual_duty",
        "duty",
        "decided_by",
        "basis",
        "dates",
        "scope",
        "links",
        "undo",
    ):
        if key not in merged and key in row:
            merged[key] = row[key]
    return merged


def is_decision_row(row: Mapping[str, object]) -> bool:
    """Return True when an issue row represents a Decision."""
    return (
        str(row.get("type") or "") == DECISION_TYPE
        or str(extract_fields(row).get("type") or "") == DECISION_TYPE
    )


def decision_id(row: Mapping[str, object], fields: Mapping[str, object]) -> str:
    for candidate in (
        fields.get("id"),
        fields.get("ID"),
        row.get("id"),
        row.get("address"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


def index_decisions(
    rows: Sequence[Mapping[str, object]],
) -> dict[str, tuple[Mapping[str, object], dict[str, object]]]:
    """Index visible Decision rows by record ID, UUID, and issue address."""
    index: dict[str, tuple[Mapping[str, object], dict[str, object]]] = {}
    for row in rows:
        if not is_decision_row(row):
            continue
        fields = extract_fields(row)
        entry = (row, fields)
        for key in (
            decision_id(row, fields),
            row.get("id"),
            row.get("address"),
            fields.get("ID"),
        ):
            if isinstance(key, str) and key.strip():
                index[key.strip()] = entry
    return index


def _decided_date(
    row: Mapping[str, object], fields: Mapping[str, object]
) -> date | None:
    if isinstance(dates := fields.get("dates"), Mapping) and (
        parsed := _parse_optional_date(
            cast("Mapping[str, object]", dates).get("decided")
        )
    ):
        return parsed
    return _parse_optional_date(fields.get("decided") or row.get("decided_at"))


def _links_map(fields: Mapping[str, object]) -> dict[str, tuple[str, ...]]:
    source = (
        cast("Mapping[str, object]", fields["links"])
        if isinstance(fields.get("links"), Mapping)
        else {}
    )
    return {field: string_tuple(source.get(field)) for field in _LINK_FIELDS}


def target_active_on(
    entry: tuple[Mapping[str, object], dict[str, object]], as_of: date
) -> bool:
    row, fields = entry
    if str(fields.get("status") or "unknown").strip().casefold() in _INACTIVE_STATUSES:
        return False
    decided = _decided_date(row, fields)
    return decided is None or decided <= as_of


def _decision_validity(
    row: Mapping[str, object],
    fields: Mapping[str, object],
    as_of_date: date,
    visible_links: Mapping[str, list[str]],
    lookup: Mapping[str, tuple[Mapping[str, object], dict[str, object]]],
) -> str:
    record_status = str(fields.get("status") or "unknown").strip().casefold()
    if record_status in _TERMINAL_INVALID or record_status == "proposed":
        return record_status
    decided = _decided_date(row, fields)
    if decided is not None and decided > as_of_date:
        return "not_yet_in_force"
    if any(
        target_active_on(lookup[t], as_of_date) for t in visible_links["superseded_by"]
    ) or (record_status == "superseded" and not _links_map(fields)["superseded_by"]):
        return "superseded"
    if any(
        target_active_on(lookup[t], as_of_date) for t in visible_links["amended_by"]
    ):
        return "amended"
    return "valid" if record_status in _ACTIVE_STATUSES else "unknown"


def _decision_authority(
    actual_duty: str,
    basis: Sequence[str],
    operator_bases: Sequence[str],
    ctx: DecisionContext,
    missing: Sequence[str],
) -> str:
    if (
        not ctx.complete
        or ctx.problems
        or missing
        or actual_duty == "unknown"
        or not basis
    ):
        return "unknown"
    duty_lower = actual_duty.casefold()
    if "operator" in duty_lower or duty_lower.lstrip("@") == "tbhb":
        return "operator" if operator_bases else "unknown"
    return "operator" if operator_bases else actual_duty


def _link_visibility(
    links: Mapping[str, tuple[str, ...]],
    lookup: Mapping[str, tuple[Mapping[str, object], dict[str, object]]],
) -> tuple[dict[str, list[str]], list[str]]:
    visible = {
        f: [t for t in targets if t != "restricted" and t in lookup]
        for f, targets in links.items()
    }
    missing = sorted(
        {
            t
            for targets in links.values()
            for t in targets
            if t == "restricted" or t not in lookup
        }
    )
    return visible, missing


def _decision_history(
    row: Mapping[str, object],
    fields: Mapping[str, object],
    visible_links: Mapping[str, list[str]],
) -> dict[str, object]:
    comments = row.get("comments") if "comments" in row else row.get("notes", [])
    return {
        "dates": fields.get("dates")
        if isinstance(fields.get("dates"), Mapping)
        else {},
        "revisions": row.get("revisions"),
        "comments": comments if isinstance(comments, list) else [],
        **{
            k: visible_links[k]
            for k in ("supersedes", "superseded_by", "amends", "amended_by")
        },
    }


def evaluate_decision(
    row: Mapping[str, object],
    *,
    index: Mapping[str, tuple[Mapping[str, object], dict[str, object]]] | None = None,
    context: DecisionContext | None = None,
) -> dict[str, object]:
    """Evaluate a Decision row's duty, basis, validity, authority, and visible links."""
    ctx = context or DecisionContext()
    as_of_date = parse_query_date(ctx.as_of)
    fields = extract_fields(row)
    did = decision_id(row, fields)
    lookup = index if index is not None else ({did: (row, fields)} if did else {})
    duty_raw = fields.get("decider") or fields.get("actual_duty") or fields.get("duty")
    actual_duty = (
        duty_raw.strip()
        if isinstance(duty_raw, str) and duty_raw.strip()
        else "unknown"
    )
    basis = list(string_tuple(fields.get("basis")))
    operator_bases = [entry for entry in basis if _is_operator_basis(entry)]
    search_leads = [entry for entry in basis if _is_relay(entry)]
    visible_links, missing = _link_visibility(_links_map(fields), lookup)
    decided = _decided_date(row, fields)
    validity = _decision_validity(row, fields, as_of_date, visible_links, lookup)
    authority = _decision_authority(actual_duty, basis, operator_bases, ctx, missing)
    result: dict[str, object] = {
        "id": did,
        "address": row.get("address"),
        "title": row.get("title"),
        "type": DECISION_TYPE,
        "issue_state": str(row.get("state") or "unknown").lower(),
        "record_status": str(fields.get("status") or "unknown").strip().casefold(),
        "actual_duty": actual_duty,
        "authority": authority,
        "basis": basis,
        "operator_bases": operator_bases,
        "search_leads": search_leads,
        "validity": validity,
        "in_force": validity in {"valid", "amended"},
        "date": as_of_date.isoformat(),
        "decided_at": decided.isoformat() if decided else None,
        "scope": list(string_tuple(fields.get("scope"))),
        "visible_links": visible_links,
        "missing_endpoints": missing,
        "index_age": ctx.index_age,
    }
    if ctx.include_history:
        result["history"] = _decision_history(row, fields, visible_links)
    return result


def scopes_overlap(
    decision_scope: tuple[str, ...], query_scope: tuple[str, ...]
) -> bool:
    """Return True when scopes overlap or either scope is empty."""
    if not query_scope or not decision_scope:
        return True
    return any(
        a == b or a.startswith(f"{b}/") or b.startswith(f"{a}/")
        for ds in decision_scope
        for qs in query_scope
        for a, b in ((ds.strip("/").casefold(), qs.strip("/").casefold()),)
    )


def fts_match_keys(
    decision_rows: Sequence[tuple[str, Mapping[str, object], dict[str, object]]],
    query: str,
) -> list[str]:
    """Return Decision keys matching query via SQLite FTS5."""
    tokens = _FTS_TOKEN.findall(query)
    if not tokens:
        needle = query.casefold()
        return [
            key
            for key, row, fields in decision_rows
            if needle
            in (
                f"{row.get('title', '')}\n{row.get('body', '')}"
                f"\n{fields.get('undo', '')}"
            ).casefold()
        ]
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute(
            "CREATE VIRTUAL TABLE decision_fts USING fts5("
            "row_key UNINDEXED, title, body, scope, decider, basis, undo)"
        )
        conn.executemany(
            "INSERT INTO decision_fts VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    key,
                    str(row.get("title") or ""),
                    str(row.get("body") or ""),
                    " ".join(string_tuple(fields.get("scope"))),
                    str(fields.get("decider") or ""),
                    " ".join(string_tuple(fields.get("basis"))),
                    str(fields.get("undo") or ""),
                )
                for key, row, fields in decision_rows
            ],
        )
        matched = conn.execute(
            "SELECT row_key FROM decision_fts "
            "WHERE decision_fts MATCH ? ORDER BY bm25(decision_fts)",
            (" ".join(f'"{tok}"' for tok in tokens),),
        ).fetchall()
    return [str(r[0]) for r in matched]
