"""Restore exported issue records into a staging directory."""

import json
import re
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


def _records(raw: bytes) -> list[Json]:
    try:
        records = cast("list[Json]", json.loads(raw)["issues"])
        valid = all(
            {"address", "title", "state"} <= record.keys() for record in records
        )
    except AttributeError, KeyError, TypeError, ValueError:
        valid = False
    if not valid:
        msg = "the bundle is not an issue export"
        raise Refused(msg)
    return records


def _matches(record: Json, staged: dict[Path, Json]) -> list[Path]:
    """Resolve the record's ID and old addresses to staged receipt paths."""
    old = {record["address"], *cast("list[str]", record.get("previous", []))}
    return [
        path
        for path, found in staged.items()
        if (record.get("id") and found.get("id") == record["id"])
        or found.get("address") in old
    ]


def _plan(
    records: list[Json], staged: dict[Path, Json], staging: Path
) -> tuple[list[_Step], list[str]]:
    taken = {path.stem for path in staged}
    steps: list[_Step] = []
    conflicts: list[str] = []
    seen: set[str] = set()
    for record in sorted(records, key=lambda r: str(r["address"])):
        address = str(record["address"])
        place = record.get("visibility", "private")
        matches = _matches(record, staged)
        if address in seen or len(matches) > 1 or place not in _PLACES:
            conflicts.append(f"{address}: duplicate, ambiguous or unplaceable record")
            continue
        seen.add(address)
        if matches:
            slug = matches[0].stem
        else:
            slug = base = _slug(record["title"])
            count = 1
            while slug in taken:
                count += 1
                slug = f"{base}-{count}"
            taken.add(slug)
        path = f"{place}/{record['state']}/{slug}.json"
        text = _text(record)
        if matches and str(matches[0]) != path:
            steps.append(_Step("move", path, text, str(matches[0])))
        if not matches or (staging / matches[0]).read_text("utf-8") != text:
            op = "replace" if matches else "create"
            steps.append(_Step(op, path, text))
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
    steps, conflicts = _plan(_records(raw), _staged(staging), staging)
    result |= {"conflicts": conflicts}
    result["operations"] = [
        {"op": s.op, "path": s.path, "sha256": sha256(s.text.encode()).hexdigest()}
        for s in steps
    ]
    if apply and steps and not conflicts:
        _apply(staging, digest, steps)
        result["applied"] = True
    return result
