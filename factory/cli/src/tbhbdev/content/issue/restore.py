"""Restore exported issue records into a staging directory."""

import json
import os
import re
from contextlib import suppress
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast
lazy import argparse
lazy from collections.abc import Callable

from tbhbdev.content.issue import export as issue_export
from tbhbdev.content.issue.read_snapshot import behind_gateway, snapshot_store
from tbhbdev.content.model import Refused

if TYPE_CHECKING:
    from tbhbdev.content.model import Json

JOURNAL = ".restore-journal.json"
_KEYS = ("address", "title", "state", "type", "labels", "fields", "graph", "updated_at")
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
    """Add the restore verb and the verbs the export and render modules add."""
    issue_export.add_flags(add, listing, view, text)
    add_render(add)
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
            return records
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
    records: list[Json], staged: dict[Path, Json], staging: Path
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


def _note(row: Json) -> str:
    """Return one note: JSON-valued frontmatter, the body, then the comments."""
    # A legacy stored row may lack "type"; render it as unknown, not a crash.
    row = {"type": None, **row}
    lines = [f"{key}: {json.dumps(row[key], sort_keys=True)}" for key in _KEYS]
    text = "---\n" + "\n".join(lines) + f"\n---\n\n{row['body']}\n"
    for comment in cast("list[Json]", row["comments"]):
        text += f"\n## Comment\n\n{comment['body']}\n"
    return text


def render(repos: list[str], out: Path) -> int:
    """Write one note per issue under OUT/<owner>/<repo>/<number>.md; return the count.

    Everything is rendered before anything is written, and OUT must be a new or
    empty directory, so a refusal or a rerun never touches an existing note.
    """
    db = Path(os.getenv("TBHBDEV_ISSUE_SNAPSHOT") or ".tbhbdev/issue-snapshot.sqlite3")
    if not db.is_file():
        msg = f"no issue snapshot at {db}"
        raise Refused(msg)
    store = snapshot_store(repos)
    if (gateway := os.environ.get("TBHBDEV_EVENT_GATEWAY")) and (
        behind := behind_gateway(store, gateway)
    ):
        raise Refused(behind)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        msg = f"{out} must be a new or empty directory"
        raise Refused(msg)
    rows = store.run_snapshot(offline=True).rows["issue"]
    notes = {
        out / f"{row['repo']}/{row['number']}.md": _note(row)
        for row in sorted(rows, key=lambda row: str(row["address"]))
    }
    for path, text in notes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return len(notes)


def add_render(add_parser: Callable[..., argparse.ArgumentParser]) -> None:
    """Register the render command."""
    parser = add_parser(
        "render",
        help="Render the issue snapshot as read-only Markdown notes.",
        epilog="The snapshot is read from TBHBDEV_ISSUE_SNAPSHOT. With "
        "TBHBDEV_EVENT_GATEWAY set, a retention gap or a backlog over 60 seconds "
        "refuses the render.",
    )
    parser.add_argument("--repo", action="append", metavar="OWNER/REPO", required=True)
    parser.add_argument("--out", type=Path, required=True, help="New or empty folder.")
    parser.set_defaults(handler=_run_render)


def _run_render(args: argparse.Namespace) -> str:
    return f"Rendered {render(args.repo, args.out)} issue notes."
