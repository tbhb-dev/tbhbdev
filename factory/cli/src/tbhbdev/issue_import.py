"""Read, check, and freeze staged issue blocks and source manifests."""

import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, NoReturn, cast

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

CRITERIA = {
    "Initiative": (1, 6),
    "Epic": (1, 6),
    "Feature": (2, 5),
    "Defect": (1, 3),
    "Chore": (1, 3),
    "Spike": (1, 3),
}
TYPES = CRITERIA.keys() | {"Task", "Incident", "Problem", "Request", "Change"}
FIELDS = {
    "type",
    "labels",
    "title",
    "criteria",
    "verification",
    "owner",
    "repo",
    "evidence",
    "parent",
    "blocked-by",
    "duplicate-of",
}
ITEM_FIELDS = {"criteria", "verification"}
RELATIONS = ("parent", "blocked-by", "duplicate-of")
PARENT_TYPES = {"Epic": "Initiative", "Feature": "Epic"}
MAX_VERIFICATION = 3
MIN_TITLE_CHARS = 15
MAX_TITLE_CHARS = 70
MIN_TITLE_WORDS = 3
TITLE_WORDS = {
    "Initiative": 12,
    "Epic": 12,
    "Feature": 14,
    "Task": 12,
    "Chore": 12,
    "Defect": 16,
    "Spike": 15,
}
TITLE_SHAPES = {
    "Epic": r"^(?!.* can )",
    "Feature": r"^[A-Z][^ ]*( [^ ]+){0,3} can [a-z]",
    "Task": r"^[A-Z][a-z]+ ",
    "Chore": r"^[A-Z][a-z]+ ",
    "Defect": r" when ",
    "Spike": r"\?$",
}


@dataclass(frozen=True)
class Block:
    id: str
    type: str
    title: str
    labels: tuple[str, ...]
    criteria: tuple[str, ...]
    verification: tuple[str, ...]
    owner: str
    repo: str
    evidence: str
    parent: str
    blocked_by: tuple[str, ...]
    duplicate_of: str

    def targets(self, relation: str) -> tuple[str, ...]:
        return {
            "parent": (self.parent,) if self.parent else (),
            "blocked-by": self.blocked_by,
            "duplicate-of": (self.duplicate_of,) if self.duplicate_of else (),
        }[relation]


@dataclass(frozen=True)
class Finding:
    id: str
    rule: str
    count: int = 1

    def __str__(self) -> str:
        return f"{self.id}: {self.rule} (count {self.count})"


def _comma_list(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _fields(lines: list[str]) -> dict[str, list[str]]:
    fields: dict[str, list[str]] = {}
    field = ""
    for raw in lines:
        line = raw.strip()
        key, colon, value = line.partition(":")
        if colon and key in FIELDS:
            if key in fields:
                message = f"repeated field {key}"
                raise ValueError(message)
            field = key
            fields[field] = [value.strip()]
        elif field == "evidence":
            fields[field].append(raw)
        elif field in ITEM_FIELDS and line.startswith("- "):
            fields[field].append(line[2:].strip())
        elif line:
            message = "expected a field or a list item"
            raise ValueError(message)
    return fields


def _block(id_: str, lines: list[str]) -> Block:
    fields = _fields(lines)

    def get(field: str) -> str:
        return fields.get(field, [""])[0]

    labels = get("labels")
    if "labels" in fields and not (labels.startswith("[") and labels.endswith("]")):
        message = "labels must be in brackets"
        raise ValueError(message)
    if any(get(field) for field in ITEM_FIELDS):
        message = "criteria and verification must use list items"
        raise ValueError(message)
    return Block(
        id_,
        get("type"),
        get("title"),
        _comma_list(labels[1:-1]),
        tuple(fields.get("criteria", [])[1:]),
        tuple(fields.get("verification", [])[1:]),
        get("owner"),
        get("repo"),
        "\n".join(fields.get("evidence", [])).strip(),
        get("parent"),
        _comma_list(get("blocked-by")),
        get("duplicate-of"),
    )


def read(source: str) -> tuple[dict[str, Block], list[Finding]]:
    preamble, *sections = re.split(r"^###(?:[ \t]+|$)", source, flags=re.MULTILINE)
    blocks: dict[str, Block] = {}
    findings: list[Finding] = []
    if preamble.strip() or not sections:
        findings.append(Finding("<file>", "expected issue blocks starting with ###"))
    seen: set[str] = set()
    for section in sections:
        heading, _, body = section.partition("\n")
        id_ = heading.strip()
        if not id_ or id_ in seen:
            findings.append(Finding(id_ or "<missing id>", "missing or repeated id"))
            continue
        seen.add(id_)
        try:
            blocks[id_] = _block(id_, body.splitlines())
        except ValueError as exc:
            findings.append(Finding(id_, str(exc)))
    return blocks, findings


def _counts(block: Block) -> list[Finding]:
    findings: list[Finding] = []
    limits = CRITERIA.get(block.type)
    count = len(block.criteria)
    if limits and not limits[0] <= count <= limits[1]:
        findings.append(
            Finding(block.id, f"criteria must be {limits[0]} to {limits[1]}", count)
        )
    if block.type == "Task":
        if count:
            findings.append(Finding(block.id, "Task must have no criteria", count))
        if not 1 <= len(block.verification) <= MAX_VERIFICATION:
            findings.append(
                Finding(
                    block.id,
                    "Task verification must be 1 to 3",
                    len(block.verification),
                )
            )
    return findings


def _check_block(block: Block, blocks: dict[str, Block]) -> list[Finding]:
    findings = _counts(block)
    if block.type not in TYPES:
        findings.append(Finding(block.id, "unknown type"))
    parent = blocks.get(block.parent)
    parent_type = parent.type if parent else ""
    if parent_type == "Task":
        findings.append(Finding(block.id, "parent is a Task"))
    required = PARENT_TYPES.get(block.type)
    if required and parent_type != required:
        findings.append(
            Finding(block.id, f"{block.type} requires a parent of type {required}")
        )
    if block.type == "Task" and not block.parent:
        findings.append(Finding(block.id, "Task requires a parent", 0))
    return findings


def in_cycle(start: str, edges: dict[str, tuple[str, ...]]) -> bool:
    pending = list(edges[start])
    seen: set[str] = set()
    while pending:
        target = pending.pop()
        if target == start:
            return True
        if target not in seen:
            seen.add(target)
            pending.extend(edges.get(target, ()))
    return False


def _check_edges(relation: str, edges: dict[str, tuple[str, ...]]) -> list[Finding]:
    findings: list[Finding] = []
    for id_, targets in edges.items():
        missing = sum(target not in edges for target in targets)
        if missing:
            findings.append(Finding(id_, f"unknown {relation} target", missing))
        if in_cycle(id_, edges):
            findings.append(Finding(id_, f"{relation} cycle"))
    return findings


def check(blocks: dict[str, Block]) -> list[Finding]:
    findings: list[Finding] = []
    for block in blocks.values():
        findings.extend(_check_block(block, blocks))
    for relation in RELATIONS:
        edges = {id_: block.targets(relation) for id_, block in blocks.items()}
        findings.extend(_check_edges(relation, edges))
    return findings


def title_warning(block: Block) -> bool:
    title = block.title
    return (
        not MIN_TITLE_CHARS <= len(title) <= MAX_TITLE_CHARS
        or not MIN_TITLE_WORDS
        <= len(title.split())
        <= TITLE_WORDS.get(block.type, MAX_TITLE_CHARS)
        or title.endswith((".", "!", ":"))
        or re.search(
            r"^(\[|\(|[A-Za-z]+-[0-9]+)|\b(?i:initiative|epic|feature|story|task|chore|defect|spike)\b",
            title,
        )
        is not None
        or re.search(TITLE_SHAPES.get(block.type, ""), title) is None
    )


PRIVATE_COMPANION_REPO = "private-companion"
COLLECTIONS = ("issues", "plans", "archive", "decisions")
DISPOSITIONS = ("active", "dropped", "adopted", "split")


@dataclass(frozen=True)
class SourceRecord:
    name: str
    collection: str
    content: bytes
    id: str = ""
    aliases: tuple[str, ...] = ()
    plan_positions: tuple[tuple[str, int], ...] = ()
    repo: str = ""
    request_key: str = ""
    disposition: str = "active"
    date: str = ""
    required_endpoint: bool = False
    birth_time_ms: int | None = None


@dataclass(frozen=True)
class FrozenEntry:
    id: str
    name: str
    collection: str
    sha256: str
    size: int
    aliases: tuple[str, ...]
    plan_positions: tuple[tuple[str, int], ...]
    repo: str
    request_key: str
    disposition: str
    required_endpoint: bool


@dataclass(frozen=True)
class SourceCounts:
    open_issues: int
    open_plans: int
    archive: int
    required_closed_endpoints: int
    decisions: int
    dropped: int
    adopted: int
    split: int


@dataclass(frozen=True)
class FrozenManifest:
    entries: tuple[FrozenEntry, ...]
    archive_ids: tuple[str, ...]
    id_map: dict[str, str]
    counts: SourceCounts
    digest: str


def _fail(msg: str) -> NoReturn:
    raise ValueError(msg)


def _validate_uuid(value: str) -> str:
    try:
        parsed = uuid.UUID(value)
    except ValueError as exc:
        msg = f"invalid UUID v4 or v7: {value}"
        raise ValueError(msg) from exc
    if parsed.version not in (4, 7):
        _fail(f"expected UUID v4 or v7, got v{parsed.version}: {value}")
    return str(parsed)


def _birth_uuid7(birth_time_ms: int | None) -> str:
    ts = birth_time_ms if birth_time_ms is not None else time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    val = ((ts & 0xFFFFFFFFFFFF) << 80) | (0x7 << 76) | (((rand >> 62) & 0xFFF) << 64)
    return str(uuid.UUID(int=val | (0x2 << 62) | (rand & ((1 << 62) - 1))))


def _safe_child(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    if not target.is_relative_to(root.resolve()):
        message = f"path escapes root: {rel}"
        raise ValueError(message)
    return target


def _write_safe(root: Path, rel: str, data: bytes) -> None:
    out = _safe_child(root, rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)


def _load_id_map(id_map_path: Path) -> dict[str, str]:
    if not id_map_path.exists():
        return {}
    raw: object = json.loads(id_map_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        message = "id map must be a JSON object"
        raise TypeError(message)
    items = cast("dict[object, object]", raw).items()
    return {str(k): _validate_uuid(str(v)) for k, v in items}


def _resolve_id(record: SourceRecord, id_map: dict[str, str]) -> str:
    if record.id:
        return _validate_uuid(record.id)
    for candidate in (record.name, *record.aliases):
        if candidate in id_map:
            return id_map[candidate]
    return _birth_uuid7(record.birth_time_ms)


def _resolve_destination(record: SourceRecord) -> str:
    if (
        record.collection == "decisions" and record.date
    ) or record.disposition == "split":
        if record.repo and record.repo != PRIVATE_COMPANION_REPO:
            message = f"destination must be {PRIVATE_COMPANION_REPO} for {record.name}"
            raise ValueError(message)
        return PRIVATE_COMPANION_REPO
    return record.repo


def _manifest_digest(
    entries: tuple[FrozenEntry, ...],
    archive_ids: tuple[str, ...],
    id_map: dict[str, str],
    counts: SourceCounts,
) -> tuple[dict[str, object], str]:
    payload: dict[str, object] = {
        "entries": [asdict(entry) for entry in entries],
        "archive_ids": list(archive_ids),
        "id_map": dict(sorted(id_map.items())),
        "counts": asdict(counts),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return payload, hashlib.sha256(encoded).hexdigest()


def _freeze_entry(
    record: SourceRecord,
    id_map: dict[str, str],
    seen_keys: set[str],
    seen_ids: set[str],
    seen_names: dict[str, str],
) -> FrozenEntry:
    if record.collection not in COLLECTIONS:
        _fail(f"unknown collection: {record.collection}")
    if record.disposition not in DISPOSITIONS:
        _fail(f"unknown disposition: {record.disposition}")
    if not record.request_key or record.request_key in seen_keys:
        _fail(f"duplicate request key: {record.request_key}")
    seen_keys.add(record.request_key)
    resolved_id = _resolve_id(record, id_map)
    if resolved_id in seen_ids:
        _fail(f"identity collision for {resolved_id}")
    seen_ids.add(resolved_id)
    for alias in (record.name, *record.aliases):
        if alias in seen_names and seen_names[alias] != resolved_id:
            _fail(f"alias collision for {alias}")
        seen_names[alias] = resolved_id
        id_map[alias] = resolved_id
    return FrozenEntry(
        resolved_id,
        record.name,
        record.collection,
        hashlib.sha256(record.content).hexdigest(),
        len(record.content),
        record.aliases,
        record.plan_positions,
        _resolve_destination(record),
        record.request_key,
        record.disposition,
        record.required_endpoint,
    )


def _count_sources(entries: tuple[FrozenEntry, ...]) -> SourceCounts:
    return SourceCounts(
        sum(e.collection == "issues" for e in entries),
        sum(e.collection == "plans" for e in entries),
        sum(e.collection == "archive" for e in entries),
        sum(e.collection == "archive" and e.required_endpoint for e in entries),
        sum(e.collection == "decisions" for e in entries),
        sum(e.disposition == "dropped" for e in entries),
        sum(e.disposition == "adopted" for e in entries),
        sum(e.disposition == "split" for e in entries),
    )


def freeze_inventory(
    records: Sequence[SourceRecord], *, backup_dir: Path, id_map_path: Path
) -> FrozenManifest:
    """Freeze source records, persist birth-time v7 IDs, and write backup."""
    id_map = _load_id_map(id_map_path)
    seen_keys: set[str] = set()
    seen_ids: set[str] = set()
    seen_names: dict[str, str] = {}
    entries = tuple(
        _freeze_entry(r, id_map, seen_keys, seen_ids, seen_names) for r in records
    )
    archive_ids = tuple(
        e.id
        for e in sorted(
            (e for e in entries if e.collection == "archive"),
            key=lambda item: not item.required_endpoint,
        )
    )
    counts = _count_sources(entries)
    payload, digest = _manifest_digest(entries, archive_ids, id_map, counts)
    manifest = FrozenManifest(
        entries, archive_ids, dict(sorted(id_map.items())), counts, digest
    )
    id_map_path.parent.mkdir(parents=True, exist_ok=True)
    id_map_path.write_text(
        json.dumps(manifest.id_map, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    backup_dir.mkdir(parents=True, exist_ok=True)
    for record in records:
        _write_safe(backup_dir, record.name, record.content)
    (backup_dir / "manifest.json").write_text(
        json.dumps(payload | {"digest": digest}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def restore_backup(backup_dir: Path, dest_dir: Path) -> FrozenManifest:
    """Restore a frozen source backup in isolation and verify its digest."""
    raw = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
    entries = tuple(
        FrozenEntry(
            e["id"],
            e["name"],
            e["collection"],
            e["sha256"],
            e["size"],
            tuple(e["aliases"]),
            tuple((p[0], int(p[1])) for p in e["plan_positions"]),
            e["repo"],
            e["request_key"],
            e["disposition"],
            bool(e["required_endpoint"]),
        )
        for e in raw["entries"]
    )
    archive_ids = tuple(raw["archive_ids"])
    id_map = {str(k): str(v) for k, v in raw["id_map"].items()}
    counts = SourceCounts(**raw["counts"])
    _, expected_digest = _manifest_digest(entries, archive_ids, id_map, counts)
    if raw["digest"] != expected_digest:
        _fail("manifest digest mismatch")
    dest_dir.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        data = _safe_child(backup_dir, entry.name).read_bytes()
        if len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
            _fail(f"hash mismatch for {entry.name}")
        _write_safe(dest_dir, entry.name, data)
    return FrozenManifest(entries, archive_ids, id_map, counts, expected_digest)
