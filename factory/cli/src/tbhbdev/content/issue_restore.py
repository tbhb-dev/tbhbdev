"""Restore exported issue records into a staging directory."""

import json
import re
from contextlib import suppress
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast
lazy import argparse
lazy from collections.abc import Callable

from tbhbdev.content import issue_export
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from tbhbdev.content_model import Json

JOURNAL = ".restore-journal.json"
BASE = ".restore-base.json"
_PLACES = ("public", "private")
_NOT_WATCHER = {"plan_order", "picker", "precedent"}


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
    restore = add("restore", help="Check or apply a restore of exported issues.")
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
    result = _restore(args.bundle, args.staging, args.digest, apply=args.apply)
    print(json.dumps(result))
    return 1 if result["conflicts"] else 0


def _slug(title: object) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(title).casefold()).strip("-") or "issue"


def _text(record: Json) -> str:
    return json.dumps(record, indent=2, sort_keys=True) + "\n"


def _staged(staging: Path) -> dict[Path, Json]:
    """Load the records already placed as <visibility>/<state>/<slug>.json."""
    found = sorted(staging.glob("*/*/*.json"))
    return {p.relative_to(staging): json.loads(p.read_text("utf-8")) for p in found}


def _records(raw: bytes) -> tuple[list[Json], dict[str, list[object]]]:
    with suppress(AttributeError, KeyError, TypeError, ValueError):
        export = json.loads(raw)
        records = cast("list[Json]", export["issues"])
        if all({"address", "title", "state"} <= record.keys() for record in records):
            if export.get("complete") is False:
                msg = "the issue export is incomplete"
                raise Refused(msg)
            if {"manifest", "manifest_sha256", "payloads"} & export.keys() and (
                problem := issue_export.seal_problem(export)
            ):
                raise Refused(problem)
            pages = cast("dict[str, list[str]]", export.get("payloads", {}))
            rows = {
                name: [row for page in held for row in json.loads(page)]
                for name, held in pages.items()
            }
            return records, rows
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
    if (staging / match).read_text("utf-8") != text:
        steps.append(_Step("replace", path, text))
    return steps


def _plan(
    records: list[Json],
    staged: dict[Path, Json],
    staging: Path,
    names: dict[str, str],
    ids: dict[str, str],
) -> tuple[list[_Step], list[str]]:
    taken = {path.stem for path in staged}
    steps: list[_Step] = []
    conflicts: list[str] = []
    seen: set[str] = set()
    for record in sorted(records, key=lambda r: str(r["address"])):
        address = str(record["address"])
        matches = _matches(record, staged)
        if (
            address in seen
            or len(matches) > 1
            or record.get("visibility", "private") not in _PLACES
        ):
            conflicts.append(f"{address}: duplicate, ambiguous or unplaceable record")
            continue
        seen.add(address)
        match = matches[0] if matches else None
        slug = match.stem if match else _slug_for(record, taken)
        steps += _steps(record, match, slug, staging)
        for name in (address, *cast("list[str]", record.get("previous", []))):
            names[name] = slug
        fields = cast("Json", record.get("fields") or {})
        ids[slug] = str(fields.get("ID") or address)
    return steps, conflicts


def _put(staging: Path, path: str, text: str) -> list[_Step]:
    target = staging / path
    if not target.exists():
        return [_Step("create", path, text)]
    return [] if target.read_text("utf-8") == text else [_Step("replace", path, text)]


def _load(path: Path) -> Json:
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def _merge(
    plan: str, three: tuple[dict[str, int], ...], ids: dict[str, str]
) -> tuple[dict[str, int], list[str]]:
    """Three-way merge one plan's positions (base, ours, theirs) by issue."""
    base, ours, theirs = three
    merged: dict[str, int] = {}
    conflicts: list[str] = []
    for name in sorted(base.keys() | ours.keys() | theirs.keys()):
        b, o, t = base.get(name), ours.get(name), theirs.get(name)
        if t in (o, b):
            pick = o
        elif o == b:
            pick = t
        else:
            msg = f"{ids.get(name, name)}: plan {plan} position was edited"
            conflicts.append(f"{msg} in staging and in the bundle")
            continue
        if pick is not None:
            merged[name] = pick
    return merged, conflicts


def _issue_rows(rows: list[object]) -> list[Json]:
    return [cast("Json", row) for row in rows if isinstance(row, dict)]


def _rename(row: object, slugs: dict[str, str]) -> object:
    if not isinstance(row, dict) or "issue" not in row:
        return row
    record = cast("Json", row)
    return record | {"issue": slugs.get(str(record["issue"]), record["issue"])}


def _watcher(
    staging: Path, payloads: dict[str, list[object]], slugs: dict[str, str]
) -> tuple[list[_Step], list[str]]:
    """Rewrite issue references in the watcher payloads to restored names."""
    steps: list[_Step] = []
    conflicts: list[str] = []
    for name in sorted(payloads.keys() - _NOT_WATCHER):
        held = payloads[name]
        issues = {str(row["issue"]) for row in _issue_rows(held) if "issue" in row}
        conflicts += [
            f"{issue}: no restored name for {name}"
            for issue in sorted(issues - slugs.keys())
        ]
        rows = [_rename(row, slugs) for row in held]
        steps += _put(staging, f"state/{name}.json", json.dumps(rows, indent=2) + "\n")
    return steps, conflicts


def _state(
    staging: Path,
    payloads: dict[str, list[object]],
    names: dict[str, str],
    ids: dict[str, str],
) -> tuple[list[_Step], list[str]]:
    """Plan the plan-position and watcher-state files from the sealed payloads."""
    recorded = _load(staging / BASE)
    slugs = cast("dict[str, str]", recorded.get("slugs", {})) | names
    base = cast("dict[str, dict[str, int]]", recorded.get("plans", {}))
    theirs: dict[str, dict[str, int]] = {}
    steps: list[_Step] = []
    conflicts: list[str] = []
    for row in payloads.get("plan_order", []):
        match row:
            case [str(plan), str(address), int(position)]:
                pass
            case _:
                msg = "plan_order: expected [plan, address, position]"
                raise Refused(msg)
        if address in slugs:
            theirs.setdefault(plan, {})[slugs[address]] = position
        else:
            conflicts.append(f"{address}: no restored name for plan {plan}")
    for plan in sorted(base.keys() | theirs.keys()):
        path = f"plans/{_slug(plan)}.json"
        ours = cast("dict[str, int]", _load(staging / path).get("positions", {}))
        three = (base.get(plan, {}), ours, theirs.get(plan, {}))
        merged, clashes = _merge(plan, three, ids)
        conflicts += clashes
        steps += _put(staging, path, _text({"positions": merged}))
    moved, missing = _watcher(staging, payloads, slugs)
    steps += moved
    conflicts += missing
    if payloads:
        steps += _put(staging, BASE, _text({"slugs": slugs, "plans": theirs}))
    return steps, conflicts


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


def _restore(bundle: Path, staging: Path, expected: str | None, *, apply: bool) -> Json:
    raw = bundle.read_bytes()
    digest = sha256(raw).hexdigest()
    result: Json = {"digest": digest, "applied": False, "operations": []}
    if expected is not None and expected != digest:
        return result | {"conflicts": [f"bundle digest {digest} is not {expected}"]}
    records, payloads = _records(raw)
    names: dict[str, str] = {}
    ids: dict[str, str] = {}
    steps, conflicts = _plan(records, _staged(staging), staging, names, ids)
    if payloads:
        more, clashes = _state(staging, payloads, names, ids)
        steps += more
        conflicts += clashes
    result |= {"conflicts": conflicts}
    result["operations"] = [
        {"op": s.op, "path": s.path, "sha256": sha256(s.text.encode()).hexdigest()}
        for s in steps
    ]
    if apply and steps and not conflicts:
        _apply(staging, digest, steps)
        result["applied"] = True
    return result
