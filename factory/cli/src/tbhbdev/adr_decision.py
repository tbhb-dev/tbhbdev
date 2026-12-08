"""Read Decision issue drafts and rulings."""

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Self, cast

from tbhbdev.content_decision_record import LINK_INVERSES, DecisionRecord
from tbhbdev.content_model import Json, Refused, split_issue_record

if TYPE_CHECKING:
    import argparse
    from datetime import date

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
_REPLACED = "superseded_by"
_FOLLOW = (_REPLACED, "amended_by")
_PRECEDENT_LIMIT = 10
_INVERSE = LINK_INVERSES | {
    inverse: forward for forward, inverse in LINK_INVERSES.items()
}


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
class _Ruling:
    issue: Json
    body: str
    values: Json
    record: DecisionRecord | None

    def validity(self, at: date) -> str:
        record = self.record
        if record is None:
            return "unknown"
        if datetime.fromisoformat(record.dates.decided).date() > at:
            return "not-yet-effective"
        if record.status in {"proposed", "rejected"}:
            return "invalid"
        if record.status in {"deprecated", "revoked", "resolved"}:
            return "invalid" if at >= datetime.now(UTC).date() else "unknown"
        return "valid"


def _ruling(row: Json) -> _Ruling | None:
    body = str(row.get("body", ""))
    try:
        body, values = split_issue_record(body)
    except TypeError, ValueError:
        body, values = "", None
    fields = values or {}
    if (row.get("type") or fields.get("type")) != DECISION_TYPE and not (
        not row.get("type") and ADR_LABEL in cast("list[str]", row.get("labels", []))
    ):
        return None
    try:
        record = DecisionRecord.from_dict(fields)
    except Refused:
        record = None
    return _Ruling(row, body, fields, record)


def _matches(rulings: dict[str, _Ruling], query: str) -> list[str]:
    terms = " ".join(f'"{word}"' for word in re.findall(r"[^\W_]+", query))
    if not terms:
        return []
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(
            "CREATE VIRTUAL TABLE ruling_text USING fts5(id UNINDEXED, title, body)"
        )
        db.executemany(
            "INSERT INTO ruling_text VALUES (?, ?, ?)",
            [(key, row.issue["title"], row.body) for key, row in rulings.items()],
        )
        sql = "SELECT id FROM ruling_text WHERE ruling_text MATCH ? ORDER BY rank, id"
        return [str(key) for (key,) in db.execute(sql, (terms,))]


type _Links = dict[str, set[str]]


def _visible_links(
    rulings: dict[str, _Ruling], endpoints: set[str]
) -> tuple[dict[str, _Links], set[str]]:
    graph: dict[str, _Links] = {key: defaultdict(set) for key in rulings}
    records = {key: row.record for key, row in rulings.items() if row.record}
    unknown = rulings.keys() - records.keys()
    unknown.update(
        key for key, row in rulings.items() if row.values.get("pending_steps")
    )
    allowed = defaultdict(lambda: set(rulings), resolves=endpoints)
    for key, record in records.items():
        for direction, links in record.links.to_dict().items():
            targets = set(links)
            graph[key][direction].update(targets & allowed[direction])
            if targets - allowed[direction]:
                unknown.add(key)
            for target in rulings.keys() & targets:
                graph[target][_INVERSE[direction]].add(key)
    return graph, unknown


def _authority(record: DecisionRecord, basis: object, endpoints: set[str]) -> str:
    if not isinstance(basis, dict):
        return "unknown"
    evidence, kind = basis.get("evidence"), basis.get("kind")
    if not isinstance(evidence, str) or evidence not in record.basis:
        return "unknown"
    if evidence.startswith(("issue:", "decision:")) and evidence not in endpoints:
        return "unknown"
    if kind == "pre-authorization" or (
        kind == "operator-direct" and record.decided_by in {"tbhb", "@tbhb"}
    ):
        return "operator"
    return "unknown"


def _precedents(
    seeds: list[str],
    graph: dict[str, _Links],
    validity: dict[str, str],
    eligible: set[str],
) -> list[str]:
    stack, seen, matches = seeds[::-1], set[str](), list[str]()
    while stack and len(matches) < _PRECEDENT_LIMIT:
        key = stack.pop()
        if key in seen or validity[key] in {"invalid", "not-yet-effective"}:
            continue
        seen.add(key)
        if key in eligible and validity[key] != "superseded":
            matches.append(key)
        for link in reversed(_FOLLOW):
            stack.extend(sorted(graph[key][link], reverse=True))
    return matches


def _result(row: _Ruling, links: _Links, validity: str, endpoints: set[str]) -> Json:
    receipt = row.record.private_receipt() if row.record else {"basis": []}
    basis = row.values.get("authority_basis")
    return receipt | {
        "id": receipt.get("id", row.issue["address"]),
        "address": row.issue["address"],
        "title": row.issue["title"],
        "state": row.issue["state"],
        "body": row.body,
        "duty": row.values.get("duty"),
        "authority_basis": basis,
        "links": {name: sorted(ids) for name, ids in links.items() if ids},
        "validity": validity,
        "authority": _authority(row.record, basis, endpoints)
        if row.record and validity != "unknown"
        else "unknown",
    }


def _validity(
    rulings: dict[str, _Ruling], graph: dict[str, _Links], unknown: set[str], at: date
) -> dict[str, str]:
    validity = {key: row.validity(at) for key, row in rulings.items()}
    unknown.update(
        key
        for key, row in rulings.items()
        if row.record
        and row.record.status == "superseded"
        and not graph[key][_REPLACED]
    )
    unknown.update(key for key, status in validity.items() if status == "unknown")
    effective = {key for key, status in validity.items() if status == "valid"}
    while gaps := {
        key
        for key in effective - unknown
        if any(graph[key][link] & unknown for link in _FOLLOW)
    }:
        unknown.update(gaps)
    replaced = {key for key in effective if graph[key][_REPLACED] & effective}
    validity.update(dict.fromkeys(replaced, "superseded"))
    validity.update(dict.fromkeys(unknown, "unknown"))
    return validity


def _select(rulings: dict[str, _Ruling], args: argparse.Namespace) -> list[str]:
    if args.decision_verb == "list":
        return list(rulings)
    if args.decision_verb in {"search", "precedent"}:
        return _matches(rulings, args.term)
    ref = args.term.casefold()
    return [
        key
        for key, row in rulings.items()
        if ref in (key.casefold(), str(row.issue["address"]).casefold())
    ]


def _issue_endpoints(rows: list[Json]) -> set[str]:
    endpoints = {f"issue:{row['address']}" for row in rows}
    for row in rows:
        if isinstance(fields := row.get("fields"), dict) and fields.get("ID"):
            endpoints.add(f"issue:{fields['ID']}")
    return endpoints


def _load(rows: list[Json]) -> tuple[dict[str, _Ruling], set[str]]:
    rulings = {
        ruling.record.id if ruling.record else str(row["address"]): ruling
        for row in rows
        if (ruling := _ruling(row))
    }
    return rulings, rulings.keys() | _issue_endpoints(rows)


def read_rulings(rows: list[Json], args: argparse.Namespace) -> list[Json]:
    """Read rulings and assess their validity as of the requested day."""
    rulings, endpoints = _load(rows)
    graph, unknown = _visible_links(rulings, endpoints)
    validity = _validity(rulings, graph, unknown, args.at)
    keys = _select(rulings, args)
    if args.decision_verb == "precedent":
        scope = set(cast("list[str]", args.scope))
        eligible = {
            key
            for key, row in rulings.items()
            if not scope
            or not row.values.get("scope")
            or scope.intersection(cast("list[str]", row.values["scope"]))
        }
        keys = _precedents(
            [key for key in keys if key in eligible], graph, validity, eligible
        )
    return [
        _result(row, graph[key], validity[key], endpoints)
        | ({"history": row.issue.get("comments", [])} if args.history else {})
        for key, row in ((key, rulings[key]) for key in keys)
    ]


type _Edge = tuple[str, str, str]


def _edges(graph: dict[str, _Links], key: str) -> set[_Edge]:
    return {
        (key, link, t) if link in LINK_INVERSES else (t, _INVERSE[link], key)
        for link, targets in graph.get(key, {}).items()
        for t in targets
    }


def _walk(
    graph: dict[str, _Links], start: list[str], depth: int
) -> tuple[dict[str, int], set[_Edge]]:
    depths: dict[str, int] = {}
    edges: set[_Edge] = set()
    frontier = start
    for level in range(depth + 1):
        fresh = [key for key in dict.fromkeys(frontier) if key not in depths]
        depths.update(dict.fromkeys(fresh, level))
        found = {e for key in fresh for e in _edges(graph, key)}
        frontier = sorted({key for edge in found for key in (edge[0], edge[2])})
        edges |= found
    edges = {e for e in edges if e[0] in depths and e[2] in depths}
    return depths, edges


def _node(key: str, row: _Ruling | None, seen: _Links, *, history: bool) -> Json:
    node: Json = {"id": key}
    if row is None:
        return node
    held = row.record.links.to_dict() if row.record else {}
    node |= {
        "title": row.issue["title"],
        "state": row.issue["state"],
        "hidden_links": sum(len(set(held[link]) - seen[link]) for link in held),
    }
    if history:
        node["history"] = row.issue.get("comments", [])
    return node


def graph_rulings(rows: list[Json], args: argparse.Namespace) -> Json:
    """Walk the visible links from the named rulings out to ``args.depth``."""
    rulings, endpoints = _load(rows)
    graph, unknown = _visible_links(rulings, endpoints)
    validity = _validity(rulings, graph, unknown, args.at)
    depths, edges = _walk(graph, _select(rulings, args), args.depth)
    nodes = [
        _node(key, rulings.get(key), graph.get(key, {}), history=args.history)
        | {"depth": depth, "validity": validity.get(key, "unknown")}
        for key, depth in depths.items()
    ]
    return {"nodes": nodes, "edges": [list(edge) for edge in sorted(edges)]}


def _finding(severity: str, key: str, code: str, message: str) -> Json:
    return {"severity": severity, "id": key, "code": code, "message": message}


def _lint_links(key: str, ruling: _Ruling, rulings: dict[str, _Ruling]) -> list[Json]:
    found: list[Json] = []
    record = cast("DecisionRecord", ruling.record)
    for direction, targets in record.links.to_dict().items():
        for target in targets:
            other = rulings.get(target)
            if other is None:
                if direction != "resolves":
                    message = f"{direction} names a ruling that is not visible"
                    found.append(_finding("warning", key, "unresolved-link", message))
            elif other.record and (
                key not in other.record.links.to_dict()[_INVERSE[direction]]
            ):
                message = f"{direction} {target}, which lacks {_INVERSE[direction]}"
                found.append(_finding("error", key, "missing-inverse", message))
    return found


def _lint_dates(key: str, ruling: _Ruling, at: date) -> list[Json]:
    record = cast("DecisionRecord", ruling.record)
    dates = record.dates
    decided = datetime.fromisoformat(dates.decided).date()
    found: list[Json] = []
    if dates.closed and datetime.fromisoformat(dates.closed).date() < decided:
        found.append(
            _finding("error", key, "closed-before-decided", "closed precedes decided")
        )
    if dates.review_by:
        review = datetime.fromisoformat(dates.review_by).date()
        if review < decided:
            found.append(
                _finding(
                    "warning",
                    key,
                    "review-before-decided",
                    "review_by precedes decided",
                )
            )
        elif review < at and record.status in {"decided", "active", "amended"}:
            found.append(
                _finding("warning", key, "review-overdue", "review_by has passed")
            )
    if ruling.values.get("pending_steps"):
        found.append(
            _finding("warning", key, "pending-steps", "a change is unfinished")
        )
    return found


def _lint_authority(key: str, ruling: _Ruling, endpoints: set[str]) -> list[Json]:
    record = cast("DecisionRecord", ruling.record)
    found: list[Json] = []
    basis = ruling.values.get("authority_basis")
    evidence = basis.get("evidence") if isinstance(basis, dict) else None
    if not isinstance(basis, dict):
        found.append(
            _finding("warning", key, "authority-missing", "no authority_basis")
        )
    elif (
        not isinstance(evidence, str)
        or evidence not in record.basis
        or (evidence.startswith(("issue:", "decision:")) and evidence not in endpoints)
    ):
        found.append(
            _finding(
                "error",
                key,
                "authority-evidence-broken",
                "authority evidence is not in the basis or not visible",
            )
        )
    elif _authority(record, basis, endpoints) == "unknown":
        found.append(
            _finding(
                "warning",
                key,
                "authority-unverified",
                "the authority basis does not establish operator authority",
            )
        )
    return found


def lint_rulings(rows: list[Json], args: argparse.Namespace) -> Json:
    """Report broken links, dates, and authority, errors before warnings."""
    rulings, endpoints = _load(rows)
    found: list[Json] = []
    for key, ruling in rulings.items():
        if ruling.record is None:
            found.append(
                _finding("error", key, "invalid-record", "the record is invalid")
            )
            continue
        found += _lint_links(key, ruling, rulings)
        found += _lint_dates(key, ruling, args.at)
        found += _lint_authority(key, ruling, endpoints)
    found.sort(key=lambda f: (f["severity"] != "error", f["id"], f["code"]))
    return {"findings": found}


_MONTH = re.compile(r"^(?=## )", re.MULTILINE)


def _month_blocks(
    rulings: dict[str, _Ruling], graph: dict[str, _Links]
) -> dict[str, str]:
    placed = sorted(
        (row.record.dates.decided, key) for key, row in rulings.items() if row.record
    )
    months: dict[str, list[str]] = defaultdict(list)
    for decided, key in placed:
        row = rulings[key]
        text = " ".join(str(row.values.get("description") or "").split())
        links = ", ".join(
            f"{name} {' '.join(sorted(ids))}"
            for name, ids in sorted(graph[key].items())
            if ids
        )
        line = f"- {decided[:10]} [{key}]: {row.issue['title']}"
        months[decided[:7]].append(
            line + (f" - {text}" if text else "") + (f" ({links})" if links else "")
        )
    return {m: f"## {m}\n\n" + "\n".join(lines) for m, lines in months.items()}


def index_rulings(rows: list[Json], args: argparse.Namespace) -> Json:
    """Rewrite the monthly index, or with ``--check`` report the months that drift."""
    rulings, endpoints = _load(rows)
    graph, _ = _visible_links(rulings, endpoints)
    blocks = _month_blocks(rulings, graph)
    text = "# Decision index\n\n" + "\n\n".join(blocks.values()) + "\n"
    current = args.file.read_text("utf-8") if args.file.exists() else ""
    held = {
        part.split("\n", 1)[0][3:]: part.strip() for part in _MONTH.split(current)[1:]
    }
    stale = sorted(
        m for m in blocks.keys() | held.keys() if blocks.get(m) != held.get(m)
    )
    if text != current and not stale:
        stale = ["index"]
    if text != current and not args.check:
        args.file.write_text(text, "utf-8")
    drift = stale if args.check else []
    return {
        "months": {
            m: hashlib.sha256(b.encode()).hexdigest() for m, b in blocks.items()
        },
        "findings": [
            _finding("error", m, "index-drift", "the index differs from the rulings")
            for m in drift
        ],
    }


def _entry(key: str, row: _Ruling, links: _Links, endpoints: set[str]) -> Json:
    basis = row.values.get("authority_basis")
    return {
        "address": row.issue["address"],
        "title": row.issue["title"],
        "state": row.issue["state"],
        "body": row.body,
        "decision": {
            "id": key,
            "authority": _authority(row.record, basis, endpoints)
            if row.record
            else "unknown",
            "authority_basis": basis,
            "evidence": list(row.record.basis) if row.record else [],
            "links": {name: sorted(ids) for name, ids in links.items() if ids},
            "history": row.issue.get("comments", []),
        },
    }


def export_rulings(rows: list[Json], args: argparse.Namespace) -> Json:
    """Bundle the named ruling and the rulings it links to, or every ruling."""
    rulings, endpoints = _load(rows)
    graph, _ = _visible_links(rulings, endpoints)
    keys = list(rulings)
    problems: list[str] = []
    if args.term is not None:
        keys = _select(rulings, args)
        if keys:
            keys = [key for key in _walk(graph, keys, 1)[0] if key in rulings]
        else:
            problems.append(f"no Decision matches {args.term}")
    mark = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return {
        "watermarks": {"start": mark, "end": mark},
        "complete": not problems,
        "problems": problems,
        "removed": [],
        "issues": [_entry(k, rulings[k], graph[k], endpoints) for k in sorted(keys)],
    }
