"""Validate Markdown decision records."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Self, cast

from tbhbdev.content_model import Json, Refused, normalize

__all__ = [
    "DECISION_STATUSES",
    "DECISION_TYPE",
    "EVIDENCE_PREFIXES",
    "LINK_INVERSES",
    "REVERSIBILITY_FIELD",
    "DecisionDates",
    "DecisionLinks",
    "DecisionRecord",
    "LinkEntry",
    "Refused",
    "StoredRecord",
    "check_decision_record",
    "deserialize_records",
    "serialize_records",
    "write_decision_record",
]

DECISION_TYPE = "Decision"
REVERSIBILITY_FIELD = "Reversibility"
DECISION_STATUSES = frozenset(
    {
        "proposed",
        "decided",
        "active",
        "superseded",
        "amended",
        "resolved",
        "deprecated",
        "revoked",
        "rejected",
    }
)
EVIDENCE_PREFIXES = frozenset({"pr", "commit", "run", "issue", "decision", "report"})
LINK_INVERSES = {
    "supersedes": "superseded_by",
    "amends": "amended_by",
    "resolves": "resolved_by",
}
_TYPED_ID = re.compile(r"^([a-z][a-z0-9_-]*):([^\s]+)$")
_COMMIT_SHA = re.compile(r"^[0-9a-f]{7,64}$")
_FLOATING_REVS = frozenset({"HEAD", "latest", "main"})
_LINKS_ENTRY = "links"

_RECORD_SECTIONS = ("Context", "Decision", "Consequences")
_RECORD_OPTIONS = "Options considered"
_RECORD_SECTION_ORDERS = {
    _RECORD_SECTIONS,
    ("Context", "Decision", _RECORD_OPTIONS, "Consequences"),
}
_RECORD_WORD_LIMITS = {"Context": 150, "Decision": 120, "Consequences": 150}
_RECORD_TOTAL_LIMIT = 450
_RECORD_OPTION_LIMIT = 5
_RECORD_OPTION_WORD_LIMIT = 25
_RECORD_TITLE_MINIMUM = 4
# A closing quote must end a sentence, end the line, or precede attribution.
_RECORD_QUOTE = re.compile(
    r"""^[^\S\n]*(?:"[^"\n]*"|'[^\n]*?'|“[^”\n]*”|‘[^\n]*?’)"""  # noqa: RUF001
    r"""(?:(?<=[.!?,]["'”’])|(?=[^\S\n]*(?:$|[,.;!?—–-])))""",  # noqa: RUF001
    re.MULTILINE,
)


# Casts narrow the normalizer's JSON model for the type checker and do not
# change runtime values. Mutations to those casts can be equivalent.
def _record_words(value: Json) -> int:
    metrics = cast("Json", value["metrics"])  # pragma: no mutate
    visible = cast("dict[str, int]", metrics["visible"])  # pragma: no mutate
    return visible["words"]


def _record_paragraphs(blocks: list[Json], refusals: list[str]) -> None:
    for block in blocks:
        if block["kind"] != "paragraph":
            children = block.get("items", block.get("blocks", []))
            _record_paragraphs(
                cast("list[Json]", children),  # pragma: no mutate
                refusals,
            )
            continue
        span = cast("dict[str, dict[str, int]]", block["span"])  # pragma: no mutate
        line = span["start"]["line"]
        source = cast("str", block["source"])  # pragma: no mutate
        paragraph = source.rstrip("\r\n")
        if "\r" in paragraph or "\n" in paragraph:
            refusals.append(f"Line {line}: write each paragraph on one source line")
        visible = cast("str", block["visible"])  # pragma: no mutate
        if _RECORD_QUOTE.search(visible):
            refusals.append(f"Line {line}: start the line without a quoted sentence")


def _record_options(block: Json, content: list[Json], refusals: list[str]) -> None:
    metrics = cast("dict[str, int]", block["metrics"])  # pragma: no mutate
    if metrics["listItems"] > _RECORD_OPTION_LIMIT:
        refusals.append(f"{_RECORD_OPTIONS} exceeds {_RECORD_OPTION_LIMIT} bullets")
    if metrics["maxListDepth"] > 1 or any(
        group["kind"] != "list" or group["style"] != "unordered" for group in content
    ):
        refusals.append(f"{_RECORD_OPTIONS} must use flat bullet lists")
        return
    items = (
        item
        for group in content
        for item in cast("list[Json]", group["items"])  # pragma: no mutate
    )
    for index, item in enumerate(items, 1):
        if _record_words(item) > _RECORD_OPTION_WORD_LIMIT:
            refusals.append(f"Option {index} exceeds {_RECORD_OPTION_WORD_LIMIT} words")


def _record_structure(draft: Json, headings: tuple[object, ...]) -> list[str]:
    refusals: list[str] = []
    if headings not in _RECORD_SECTION_ORDERS:
        refusals.append(
            "Use these H2 sections in order: Context, Decision, "
            "optional Options considered, Consequences"
        )
    metrics = cast("dict[str, int]", draft["metrics"])  # pragma: no mutate
    if metrics["atxHeadings"] + metrics["setextHeadings"] != 1 + sum(
        heading is not None for heading in headings
    ):
        refusals.append("Use headings only for the H1 title and H2 sections")
    if metrics["tables"]:
        refusals.append("Remove tables")
    if metrics["fencedCodeBlocks"] or metrics["indentedCodeBlocks"]:
        refusals.append("Remove code blocks")
    if metrics["blockQuotes"]:
        refusals.append("Remove block quotes")
    if _record_words(draft) > _RECORD_TOTAL_LIMIT:
        refusals.append(f"Record body exceeds {_RECORD_TOTAL_LIMIT} words")
    return refusals


def check_decision_record(markdown: str) -> list[str]:
    """Return body refusals, or an empty list when the record passes."""
    try:
        # These fields describe the normalized draft. The check reads its body.
        draft = normalize(
            markdown,
            object="record",  # pragma: no mutate
            variant="decision-record",  # pragma: no mutate
            metadata={},  # pragma: no mutate
        )
    except ValueError as exc:
        return [str(exc)]
    blocks = cast("dict[str, Json]", draft["blocks"])  # pragma: no mutate
    order = cast("list[str]", draft["blockOrder"])  # pragma: no mutate
    sections = [blocks[key] for key in order[1:]]
    refusals = _record_structure(
        draft, tuple(block.get("heading") for block in sections)
    )
    title = blocks["title"]
    visible = cast("str", title["visible"])  # pragma: no mutate
    if _record_words(title) < _RECORD_TITLE_MINIMUM:
        refusals.append(f"Title needs at least {_RECORD_TITLE_MINIMUM} words")
    if visible.endswith((":", "?")):
        refusals.append("End the title without a colon or question mark")
    if _RECORD_QUOTE.search(visible):
        refusals.append("Start the title without a quoted sentence")
    for block in sections:
        heading = cast("str", block.get("heading", ""))  # pragma: no mutate
        limit = _RECORD_WORD_LIMITS.get(heading)
        if limit is not None and _record_words(block) > limit:
            refusals.append(f"{heading} exceeds {limit} words")
        content = cast("list[Json]", block["content"])  # pragma: no mutate
        if heading == _RECORD_OPTIONS:
            _record_options(block, content, refusals)
        _record_paragraphs(content, refusals)
    return refusals


def _parse_typed_id(value: str) -> tuple[str, str]:
    match = _TYPED_ID.fullmatch(value)
    if match is None:
        message = f"Expected typed ID '<prefix>:<id>', got {value!r}"
        raise Refused(message)
    return match.group(1), match.group(2)


def _validate_evidence(entry: str) -> str:
    prefix, revision = _parse_typed_id(entry)
    if prefix not in EVIDENCE_PREFIXES:
        message = f"Unsupported evidence prefix {prefix!r}"
        raise Refused(message)
    if revision in _FLOATING_REVS:
        message = f"Evidence entry {entry!r} must use an exact revision"
        raise Refused(message)
    if prefix == "commit" and _COMMIT_SHA.fullmatch(revision) is None:
        message = f"Commit evidence {entry!r} must use a lowercase hex revision"
        raise Refused(message)
    return entry


def _validate_iso_date(value: str | None, field: str) -> None:
    if value is None:
        return
    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        message = f"Invalid ISO date for {field}: {value!r}"
        raise Refused(message) from exc


def _require_text(value: str, field: str) -> None:
    if not value.strip():
        message = f"Decision record requires non-empty {field}"
        raise Refused(message)


@dataclass(frozen=True)
class DecisionDates:
    """Dates stored on a Decision issue record."""

    decided: str
    created: str | None = None
    closed: str | None = None
    review_by: str | None = None

    def __post_init__(self) -> None:
        _validate_iso_date(self.decided, "decided")
        _validate_iso_date(self.created, "created")
        _validate_iso_date(self.closed, "closed")
        _validate_iso_date(self.review_by, "review_by")

    def to_dict(self) -> dict[str, str]:
        """Serialize non-empty dates to a mapping."""
        return {
            key: value
            for key in ("decided", "created", "closed", "review_by")
            if isinstance(value := getattr(self, key), str)
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Self:
        """Build DecisionDates from a serialized mapping."""
        decided = data.get("decided")
        if not isinstance(decided, str):
            message = "Decision dates require a string 'decided' value"
            raise Refused(message)
        optional = {key: data.get(key) for key in ("created", "closed", "review_by")}
        for key, value in optional.items():
            if value is not None and not isinstance(value, str):
                message = f"Decision date {key!r} must be a string"
                raise Refused(message)
        return cls(
            decided=decided,
            created=cast("str | None", optional["created"]),
            closed=cast("str | None", optional["closed"]),
            review_by=cast("str | None", optional["review_by"]),
        )


@dataclass(frozen=True)
class DecisionLinks:
    """Typed forward and inverse links between decisions and issues."""

    supersedes: tuple[str, ...] = ()
    superseded_by: tuple[str, ...] = ()
    amends: tuple[str, ...] = ()
    amended_by: tuple[str, ...] = ()
    resolves: tuple[str, ...] = ()
    resolved_by: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for forward, inverse in LINK_INVERSES.items():
            for key in (forward, inverse):
                for item in cast("tuple[str, ...]", getattr(self, key)):
                    _parse_typed_id(item)

    def to_dict(self) -> dict[str, list[str]]:
        """Serialize all link arrays as lists of typed IDs."""
        return {
            key: list(cast("tuple[str, ...]", getattr(self, key)))
            for pair in LINK_INVERSES.items()
            for key in pair
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Self:
        """Build DecisionLinks from a serialized mapping."""
        parsed: dict[str, tuple[str, ...]] = {}
        for pair in LINK_INVERSES.items():
            for key in pair:
                raw = data.get(key, [])
                if not isinstance(raw, list) or not all(
                    isinstance(item, str) for item in cast("list[object]", raw)
                ):
                    message = f"Link field {key!r} must be a list of typed IDs"
                    raise Refused(message)
                parsed[key] = tuple(cast("list[str]", raw))
        return cls(**parsed)


@dataclass(frozen=True)
class DecisionRecord:
    """Structured validity, authority, basis, undo, and links for a Decision."""

    id: str
    status: str
    reversible: bool
    decider: str
    decided_by: str
    dates: DecisionDates
    basis: tuple[str, ...]
    undo: str
    links: DecisionLinks = DecisionLinks()
    type: str = DECISION_TYPE

    def __post_init__(self) -> None:
        _parse_typed_id(self.id)
        if self.type != DECISION_TYPE:
            message = f"Decision record type must be {DECISION_TYPE!r}"
            raise Refused(message)
        if self.status not in DECISION_STATUSES:
            message = f"Invalid lowercase decision status {self.status!r}"
            raise Refused(message)
        _require_text(self.decider, "decider")
        _require_text(self.decided_by, "decided_by")
        _require_text(self.undo, "undo")
        for entry in self.basis:
            _validate_evidence(entry)

    def project_fields(self) -> dict[str, str]:
        """Map decision attributes to GitHub project fields."""
        return {
            REVERSIBILITY_FIELD: "reversible" if self.reversible else "irreversible"
        }

    def private_receipt(self) -> dict[str, object]:
        """Return the private receipt keeping decider and decided_by raw."""
        return {
            "id": self.id,
            "type": self.type,
            "status": self.status,
            "reversible": self.reversible,
            "decider": self.decider,
            "decided_by": self.decided_by,
            "dates": self.dates.to_dict(),
            "basis": list(self.basis),
            "undo": self.undo,
            "links": self.links.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Self:
        """Build a DecisionRecord from a serialized mapping."""
        record_id = data.get("id")
        status = data.get("status")
        reversible = data.get("reversible")
        decider = data.get("decider")
        decided_by = data.get("decided_by")
        undo = data.get("undo")
        record_type = data.get("type", DECISION_TYPE)
        dates_raw = data.get("dates")
        basis_raw = data.get("basis")
        links_raw = data.get("links", {})
        if not (
            isinstance(record_id, str)
            and isinstance(status, str)
            and isinstance(reversible, bool)
            and isinstance(decider, str)
            and isinstance(decided_by, str)
            and isinstance(undo, str)
            and isinstance(record_type, str)
            and isinstance(dates_raw, Mapping)
            and isinstance(basis_raw, list)
            and all(isinstance(item, str) for item in cast("list[object]", basis_raw))
            and isinstance(links_raw, Mapping)
        ):
            message = "Invalid DecisionRecord payload"
            raise Refused(message)
        return cls(
            id=record_id,
            status=status,
            reversible=reversible,
            decider=decider,
            decided_by=decided_by,
            dates=DecisionDates.from_dict(cast("Mapping[str, object]", dates_raw)),
            basis=tuple(cast("list[str]", basis_raw)),
            undo=undo,
            links=DecisionLinks.from_dict(cast("Mapping[str, object]", links_raw)),
            type=record_type,
        )


@dataclass(frozen=True)
class LinkEntry:
    """Links-only entry for a target, such as an issue, that has no record."""

    id: str
    links: DecisionLinks = DecisionLinks()

    def __post_init__(self) -> None:
        _parse_typed_id(self.id)

    def private_receipt(self) -> dict[str, object]:
        """Return the serialized links-only entry."""
        return {"entry": _LINKS_ENTRY, "id": self.id, "links": self.links.to_dict()}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Self:
        """Build a LinkEntry from a serialized mapping."""
        record_id = data.get("id")
        links_raw = data.get("links", {})
        if not (isinstance(record_id, str) and isinstance(links_raw, Mapping)):
            message = "Invalid LinkEntry payload"
            raise Refused(message)
        return cls(
            id=record_id,
            links=DecisionLinks.from_dict(cast("Mapping[str, object]", links_raw)),
        )


StoredRecord = DecisionRecord | LinkEntry


def _with_link[T: (DecisionRecord, LinkEntry)](
    record: T, field: str, target_id: str
) -> T:
    existing = cast("tuple[str, ...]", getattr(record.links, field))
    if target_id in existing:
        return record
    updated_links = replace(record.links, **{field: (*existing, target_id)})
    return replace(record, links=updated_links)


def write_decision_record(
    records: Mapping[str, StoredRecord], record: DecisionRecord
) -> dict[str, StoredRecord]:
    """Store a DecisionRecord and mirror all typed links both ways.

    A missing `resolves` target gets a links-only entry so its `resolved_by`
    backlink is kept.
    """
    updated = dict(records)
    updated[record.id] = record
    for forward, inverse in LINK_INVERSES.items():
        for target_id in cast("tuple[str, ...]", getattr(record.links, forward)):
            if target_id not in updated and forward == "resolves":
                updated[target_id] = LinkEntry(id=target_id)
            if target_id in updated:
                updated[target_id] = _with_link(updated[target_id], inverse, record.id)
        for source_id in cast("tuple[str, ...]", getattr(record.links, inverse)):
            if source_id in updated:
                updated[source_id] = _with_link(updated[source_id], forward, record.id)
    return updated


def serialize_records(records: Mapping[str, StoredRecord]) -> str:
    """Serialize a mapping of stored records to JSON."""
    payload = {key: record.private_receipt() for key, record in records.items()}
    return json.dumps(payload, indent=2)


def deserialize_records(payload: str) -> dict[str, StoredRecord]:
    """Deserialize a JSON mapping of stored records.

    Payloads holding only Decision records still load unchanged.
    """
    raw = json.loads(payload)
    if not isinstance(raw, dict):
        message = "Expected JSON object of decision records"
        raise Refused(message)
    return {
        key: _stored_from_dict(cast("Mapping[str, object]", value))
        for key, value in cast("dict[object, object]", raw).items()
        if isinstance(key, str) and isinstance(value, Mapping)
    }


def _stored_from_dict(value: Mapping[str, object]) -> StoredRecord:
    if value.get("entry") == _LINKS_ENTRY:
        return LinkEntry.from_dict(value)
    return DecisionRecord.from_dict(value)
