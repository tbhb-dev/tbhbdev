"""Read, check, and freeze staged issue blocks and source manifests."""

import hashlib
import json
import os
import re
import time
import uuid
from collections import Counter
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
    aliases: tuple[str, ...]
    plan_positions: tuple[tuple[str, int], ...]
    repo: str
    request_key: str
    disposition: str
    required_endpoint: bool


@dataclass(frozen=True)
class FrozenManifest:
    entries: tuple[FrozenEntry, ...]
    archive_ids: tuple[str, ...]
    id_map: dict[str, str]
    counts: dict[str, int]
    digest: str


@dataclass(frozen=True)
class LegacyNote:
    id: str
    type: str
    status: str
    merged_pr: bool = False
    ready: bool = False


@dataclass(frozen=True)
class StatusMapping:
    id: str
    work_status: str
    reason: str


def _map_status(note: LegacyNote) -> StatusMapping:
    match note.status:
        case "Open":
            status, reason = "Draft", "open note has not been refined"
        case "Unverified" if note.type != "Defect":
            status, reason = "Draft", "unverified note needs verification"
        case "Verified" if note.ready:
            status, reason = "Ready", "verified note passes the Ready gate"
        case "Verified":
            status, reason = "Draft", "verified note does not pass the Ready gate"
        case "Proposed":
            status, reason = "Draft", "proposal awaits a decision"
        case "Done" if note.merged_pr:
            status, reason = "Merged", "done note has a merged pull request"
        case "Done":
            status, reason = "Draft", "done note has no merged pull request"
        case _:
            _fail(f"unmapped legacy status for {note.id}: {note.status} {note.type}")
    return StatusMapping(note.id, status, reason)


def map_statuses(
    notes: Sequence[LegacyNote],
) -> tuple[list[StatusMapping], dict[str, str]]:
    """Map legacy statuses to Work statuses and keep each original spelling."""
    return [_map_status(n) for n in notes], {n.id: n.status for n in notes}


def proposed_decisions(notes: Sequence[LegacyNote]) -> list[str]:
    """List Decision notes that are still Proposed."""
    return [n.id for n in notes if n.type == "Decision" and n.status == "Proposed"]


def _fail(msg: str) -> NoReturn:
    raise ValueError(msg)


def _validate_uuid(value: str) -> str:
    parsed = uuid.UUID(value)
    if parsed.version not in (4, 7):
        _fail(f"expected UUID v4 or v7, got v{parsed.version}: {value}")
    return str(parsed)


def _birth_uuid7(birth_time_ms: int | None) -> str:
    ts = birth_time_ms if birth_time_ms is not None else time.time_ns() // 1_000_000
    r = int.from_bytes(os.urandom(10), "big")
    v = ((ts & 0xFFFFFFFFFFFF) << 80) | (0x7 << 76) | (((r >> 62) & 0xFFF) << 64)
    return str(uuid.UUID(int=v | (0x2 << 62) | (r & ((1 << 62) - 1))))


def _safe_child(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    if not target.is_relative_to(root.resolve()):
        _fail(f"path escapes root: {rel}")
    return target


def _write_safe(root: Path, rel: str, data: bytes) -> None:
    out = _safe_child(root, rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _load_id_map(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        _fail("id map must be a JSON object")
    items = cast("dict[object, object]", raw).items()
    return {str(k): _validate_uuid(str(v)) for k, v in items}


def _digest(payload: dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _entry_repo(rec: SourceRecord) -> str:
    if (rec.collection == "decisions" and rec.date) or rec.disposition == "split":
        if rec.repo and rec.repo != PRIVATE_COMPANION_REPO:
            _fail(f"destination must be {PRIVATE_COMPANION_REPO} for {rec.name}")
        return PRIVATE_COMPANION_REPO
    return rec.repo


def _freeze_entry(
    rec: SourceRecord,
    id_map: dict[str, str],
    seen: tuple[set[str], set[str], set[str]],
) -> FrozenEntry:
    seen_keys, seen_ids, seen_names = seen
    if rec.collection not in COLLECTIONS or rec.disposition not in DISPOSITIONS:
        _fail(f"invalid collection or disposition for {rec.name}")
    if not rec.request_key or rec.request_key in seen_keys:
        _fail(f"duplicate request key: {rec.request_key}")
    seen_keys.add(rec.request_key)
    rid = (
        _validate_uuid(rec.id)
        if rec.id
        else next((id_map[c] for c in (rec.name, *rec.aliases) if c in id_map), "")
        or _birth_uuid7(rec.birth_time_ms)
    )
    if rid in seen_ids:
        _fail(f"identity collision for {rid}")
    seen_ids.add(rid)
    names = (rec.name, *rec.aliases)
    for name in names:
        if name in seen_names:
            _fail(f"alias collision for {name}")
    seen_names.update(names)
    id_map.update(dict.fromkeys(names, rid))
    return FrozenEntry(
        rid,
        rec.name,
        rec.collection,
        hashlib.sha256(rec.content).hexdigest(),
        rec.aliases,
        rec.plan_positions,
        _entry_repo(rec),
        rec.request_key,
        rec.disposition,
        rec.required_endpoint,
    )


def freeze_inventory(
    records: Sequence[SourceRecord], *, backup_dir: Path, id_map_path: Path
) -> FrozenManifest:
    """Freeze source records, persist birth-time v7 IDs, and write backup."""
    id_map = _load_id_map(id_map_path)
    seen: tuple[set[str], set[str], set[str]] = (set(), set(), set())
    entries = tuple(_freeze_entry(r, id_map, seen) for r in records)
    arch = sorted(
        (e for e in entries if e.collection == "archive"),
        key=lambda x: not x.required_endpoint,
    )
    archive_ids = tuple(e.id for e in arch)
    col, disp = (
        Counter(e.collection for e in entries),
        Counter(e.disposition for e in entries),
    )
    counts = {
        "open_issues": col["issues"],
        "open_plans": col["plans"],
        "archive": len(arch),
        "required_closed_endpoints": sum(e.required_endpoint for e in arch),
        "decisions": col["decisions"],
        "dropped": disp["dropped"],
        "adopted": disp["adopted"],
        "split": disp["split"],
    }
    sorted_map = dict(sorted(id_map.items()))
    payload: dict[str, object] = {
        "entries": [asdict(e) for e in entries],
        "archive_ids": list(archive_ids),
        "id_map": sorted_map,
        "counts": counts,
    }
    digest = _digest(payload)
    _write_json(id_map_path, sorted_map)
    for rec in records:
        _write_safe(backup_dir, rec.name, rec.content)
    _write_json(backup_dir / "manifest.json", payload | {"digest": digest})
    return FrozenManifest(entries, archive_ids, sorted_map, counts, digest)


def restore_backup(backup_dir: Path, dest_dir: Path) -> str:
    """Restore a frozen source backup in isolation and verify its digest."""
    raw = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
    expected = _digest({k: v for k, v in raw.items() if k != "digest"})
    if raw["digest"] != expected:
        _fail("manifest digest mismatch")
    for entry in raw["entries"]:
        data = _safe_child(backup_dir, entry["name"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            _fail(f"hash mismatch for {entry['name']}")
        _write_safe(dest_dir, entry["name"], data)
    return expected
