"""Restore exported issue records into a staging directory."""

import json
import os
import re
from contextlib import suppress
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast
lazy import argparse
lazy from collections.abc import Callable, Sequence

from tbhbdev.content import issue_export
from tbhbdev.content_model import Refused
from tbhbdev.support import locks

if TYPE_CHECKING:
    from tbhbdev.content_model import Json

JOURNAL = ".restore-journal.json"
_ORDER = "plan-order.json"
_PICKUP = "pickup.json"
_PLACES = ("public", "private")


class _Step(NamedTuple):
    op: str
    path: str
    text: str
    source: str | None = None


def add_flags(
    add: Callable[..., argparse.ArgumentParser],
    listing: argparse.ArgumentParser,
    view: argparse.ArgumentParser,
    text: Callable[[str], str],
) -> None:
    """Add the restore verb and the verbs the export module adds."""
    issue_export.add_flags(add, listing, view, text)
    restore = add(
        "restore",
        help="Check or apply a restore of exported issues.",
        epilog="Sealed bundles compare picker plan_positions with plan_order and any"
        " local edits in DIR/plan-order.json. Use [plan ID, issue ID, position] rows."
        " Pass DIR/pickup.json to issue pickup to replay the restored state.",
    )
    restore.add_argument("bundle", type=Path, help="Private export bundle (JSON).")
    restore.add_argument("--staging", type=Path, required=True, metavar="DIR")
    restore.add_argument("--digest", help="Bundle digest reported by a check.")
    restore.add_argument("--apply", action="store_true", help="Write; default checks.")


def run_if_requested(args: argparse.Namespace) -> int | None:
    """Run the restore verb, or defer to the export module's verbs."""
    if args.verb != "restore":
        return issue_export.run_if_requested(args)
    if args.apply and args.digest is None:
        msg = "apply needs the bundle digest reported by a check"
        raise Refused(msg)
    raw = args.bundle.read_bytes()
    digest = sha256(raw).hexdigest()
    result: Json = {"digest": digest, "applied": False, "operations": []}
    if args.digest not in {None, digest}:
        conflicts = [f"bundle digest {digest} is not {args.digest}"]
    else:
        export = _bundle(raw)
        staging: Path = args.staging
        if args.apply:
            staging.mkdir(parents=True, exist_ok=True)
            with locks.locked_path(staging, os.O_RDONLY):
                steps, conflicts = _restore(export, staging)
                if steps and not conflicts:
                    _apply(staging, digest, steps)
                    result["applied"] = True
        else:
            steps, conflicts = _restore(export, staging)
        result["operations"] = [
            {"op": s.op, "path": s.path, "sha256": sha256(s.text.encode()).hexdigest()}
            for s in steps
        ]
    print(json.dumps(result | {"conflicts": conflicts}))
    return 1 if conflicts else 0


def _slug(title: object) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(title).casefold()).strip("-") or "issue"


def _text(record: object) -> str:
    return json.dumps(record, indent=2, sort_keys=True) + "\n"


def _staged(path: Path, default: object) -> object:
    return cast("object", json.loads(path.read_bytes())) if path.exists() else default


def _bundle(raw: bytes) -> Json:
    with suppress(AttributeError, KeyError, TypeError, ValueError):
        export = cast("Json", json.loads(raw))
        records = cast("list[Json]", export["issues"])
        if all({"address", "title", "state"} <= record.keys() for record in records):
            if export.get("complete") is False:
                msg = "the issue export is incomplete"
                raise Refused(msg)
            if {"manifest", "manifest_sha256", "payloads"} & export.keys() and (
                problem := issue_export.seal_problem(export)
            ):
                raise Refused(problem)
            return export
    msg = "the bundle is not an issue export"
    raise Refused(msg)


def _matches(record: Json, staged: dict[Path, Json]) -> list[Path]:
    """Resolve the record's ID and old addresses to staged receipt paths."""
    old = {record["address"], *cast("list[str]", record.get("previous", []))}
    return [
        path
        for path, found in staged.items()
        if (record.get("id") and found.get("id") == record["id"])
        or found.get("address") in old
    ]


def _slug_for(record: Json, taken: set[str]) -> str:
    """Reserve a slug no staged record or earlier record in the bundle uses."""
    slug = base = _slug(record["title"])
    count = 1
    while slug in taken:
        count += 1
        slug = f"{base}-{count}"
    taken.add(slug)
    return slug


def _steps(record: Json, match: Path | None, slug: str, staging: Path) -> list[_Step]:
    path = f"{record.get('visibility', 'private')}/{record['state']}/{slug}.json"
    text = _text(record)
    if match is None:
        return [_Step("create", path, text)]
    steps = [_Step("move", path, text, str(match))] if str(match) != path else []
    return steps + _replacement(staging / match, path, text)


def _replacement(current: Path, target: str, text: str) -> list[_Step]:
    if not current.exists():
        return [_Step("create", target, text)]
    return (
        [] if current.read_text("utf-8") == text else [_Step("replace", target, text)]
    )


def _plan(
    records: list[Json],
    staging: Path,
    ids: dict[str, str],
    slugs: dict[str, str],
) -> tuple[list[_Step], list[str]]:
    found = sorted(staging.glob("*/*/*.json"))
    staged = {
        path.relative_to(staging): cast("Json", json.loads(path.read_bytes()))
        for path in found
    }
    taken = {path.stem for path in staged}
    steps: list[_Step] = []
    conflicts: list[str] = []
    seen: set[str] = set()
    for record in sorted(records, key=lambda r: str(r["address"])):
        address = str(record["address"]).casefold()
        identifier = str(record.get("id") or address).casefold()
        matches = _matches(record, staged)
        if (
            address in seen
            or identifier in seen
            or len(matches) > 1
            or record.get("visibility", "private") not in _PLACES
        ):
            conflicts.append(f"{address}: duplicate, ambiguous or unplaceable record")
            continue
        seen.update((address, identifier))
        match = matches[0] if matches else None
        slug = match.stem if match else _slug_for(record, taken)
        slugs[identifier] = slug
        ids.update(
            {address: identifier, slug.casefold(): identifier, identifier: identifier}
        )
        for old in cast("list[str]", record.get("previous", [])):
            ids[old.casefold()] = identifier
        if match:
            ids[str(staged[match]["address"]).casefold()] = identifier
        steps += _steps(record, match, slug, staging)
    return steps, conflicts


def _positions(
    rows: Sequence[object], ids: dict[str, str]
) -> dict[tuple[str, str], int]:
    positions: dict[tuple[str, str], int] = {}
    msg = "expected a plan ID, issue reference and integer position"
    for row in rows:
        if not isinstance(row, list):
            raise Refused(msg)
        try:
            plan, ref, rank = cast("list[object]", row)
        except ValueError as exc:
            raise Refused(msg) from exc
        if (
            not isinstance(plan, str)
            or not isinstance(ref, str)
            or type(rank) is not int
        ):
            raise Refused(msg)
        key = plan, ids.get(ref.casefold(), ref)
        if key in positions:
            duplicate = f"{plan}: duplicate position for {key[1]}"
            raise Refused(duplicate)
        positions[key] = rank
    return positions


def _rows(pages: list[str]) -> list[object]:
    return [row for page in pages for row in json.loads(page)]


def _edits(
    base: dict[tuple[str, str], int], version: dict[tuple[str, str], int]
) -> dict[tuple[str, str], int | None]:
    return {
        key: version.get(key)
        for key in base.keys() | version.keys()
        if version.get(key) != base.get(key)
    }


def _plan_settings(context: Json) -> dict[str, Json]:
    return {
        str(plan["id"]): plan | {"issues": []}
        for plan in cast("list[Json]", context.get("plans", []))
    }


def _renamed(
    record: object, field: str, ids: dict[str, str], slugs: dict[str, str]
) -> object:
    if isinstance(record, dict) and isinstance(ref := record.get(field), str):
        identifier = ids.get(ref.casefold(), ref)
        return record | {field: slugs.get(identifier, identifier)}
    return record


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _journal(staging: Path, digest: str, steps: list[_Step], status: str) -> None:
    entries = [
        {
            "op": step.op,
            "path": step.path,
            "from": step.source,
            "sha256": sha256(step.text.encode()).hexdigest(),
        }
        for step in steps
    ]
    payload = {"bundle": digest, "operations": entries, "status": status}
    _write(staging / JOURNAL, json.dumps(payload, indent=2) + "\n")


def _apply(staging: Path, digest: str, steps: list[_Step]) -> None:
    _journal(staging, digest, steps, "pending")
    for step in steps:
        target = staging / step.path
        if step.op == "move":
            target.parent.mkdir(parents=True, exist_ok=True)
            (staging / cast("str", step.source)).replace(target)
        else:
            _write(target, step.text)
    _journal(staging, digest, steps, "done")


def _restore(export: Json, staging: Path) -> tuple[list[_Step], list[str]]:
    """Plan issue writes and merge membership by stable ID before staging replay."""
    pickup = staging / _PICKUP
    pages = cast("dict[str, list[str]]", export.get("payloads", {}))
    current = cast("Json", _staged(pickup, {}) if pages else {})
    ids = cast("dict[str, str]", current.get("id_map", {})).copy()
    picker = cast("list[Json]", _rows(pages.get("picker", [])))
    checkpoint: Json = next((row for row in picker if "plans" in row), {})
    slugs: dict[str, str] = {}
    steps, conflicts = _plan(cast("list[Json]", export["issues"]), staging, ids, slugs)
    if not pages or conflicts:
        return steps, conflicts

    aliases = cast("dict[str, str]", checkpoint.get("id_map", {}))
    source_ids = ids | aliases
    ids = aliases | ids
    base_rows = [
        [plan, row["id"], rank]
        for row in picker
        for plan, rank in cast("dict[str, int]", row.get("plan_positions", {})).items()
    ]
    order = staging / _ORDER
    base = _positions(base_rows, ids)
    local = _positions(cast("list[object]", _staged(order, base_rows)), ids)
    saved = _positions(_rows(pages["plan_order"]), source_ids)
    local_edits, saved_edits = _edits(base, local), _edits(base, saved)
    conflicts.extend(
        f"{key[0]}: overlapping plan edit for {key[1]}"
        for key in sorted(local_edits.keys() & saved_edits.keys())
        if local_edits[key] != saved_edits[key]
    )
    merged = sorted(
        (
            (*key, rank)
            for key, rank in (local | saved_edits).items()
            if rank is not None
        ),
        key=lambda row: (row[0], row[2], row[1]),
    )

    plans = _plan_settings(checkpoint) | _plan_settings(current)
    for plan, identifier, _rank in merged:
        entry = plans.setdefault(
            plan, {"id": plan, "active": False, "priority": 0, "slots": 0, "issues": []}
        )
        cast("list[str]", entry["issues"]).append(slugs.get(identifier, identifier))
    context = (
        current
        | checkpoint
        | {
            "plans": list(plans.values()),
            "id_map": ids,
            "id_to_slug": slugs,
        }
    )
    for kind in issue_export.LOOP_PAYLOADS:
        context[kind] = [
            _renamed(row, "issue", source_ids, slugs) for row in _rows(pages[kind])
        ]
    steps += _replacement(order, _ORDER, _text(merged))
    steps += _replacement(
        pickup, _PICKUP, _text(_renamed(context, "focus", source_ids, slugs))
    )
    return steps, conflicts
