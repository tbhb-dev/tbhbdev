# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Hash identity IDs and prepare references for writers."""

import hashlib
import json
import re
from typing import cast
lazy from collections.abc import Iterable, Mapping
lazy from uuid import UUID

HASH_RE = re.compile(r"sha-256-64:[0-9a-f]{16}")
RUN_SLUG_NAME_LIMIT = 54  # A 63-character label reserves nine for "-" and the suffix.


type Json = dict[str, object]


def sha256_64(raw: object) -> str:
    """Hash a raw ID to ``sha-256-64:`` plus the first 16 hex of its SHA-256."""
    return "sha-256-64:" + hashlib.sha256(str(raw).encode()).hexdigest()[:16]


def format_run_references(
    runs: Iterable[tuple[UUID, str] | str], *, include_identity: bool
) -> tuple[list[dict[str, str] | str], list[str]]:
    """Return issue run entries and trailers in contribution order.

    A resolved run supplies its UUID and name. An unresolved string stays
    verbatim in the entries and has no trailer. Destinations that restrict
    raw identities get only the resolved runs' hashed trailers.
    """
    entries: list[dict[str, str] | str] = []
    trailers: list[str] = []
    for run in runs:
        if isinstance(run, str):
            if include_identity:
                entries.append(run)
            continue
        run_id, name = run
        trailers.append(f"Run: run={sha256_64(run_id)}")
        if include_identity:
            prefix = re.sub(r"[^a-z0-9]+", "-", name.lower()).lstrip("-")
            prefix = prefix[:RUN_SLUG_NAME_LIMIT].rstrip("-")
            suffix = run_id.hex[-8:]
            slug = f"{prefix}-{suffix}" if prefix else suffix
            entries.append({"id": str(run_id), "name": name, "slug": slug})
    return entries, trailers


def hx(hashed: str) -> str:
    """The hex part of a ``sha-256-64:`` hash."""
    return hashed.split(":")[1]


def as_str(value: object) -> str | None:
    """The value if it is a non-empty string, else None."""
    return value if isinstance(value, str) and value else None


def as_dict(value: object) -> Json | None:
    """The value if it is a JSON object, else None."""
    if isinstance(value, dict):
        return cast("Json", value)  # pragma: no mutate -- a runtime no-op
    return None


def first_str(data: Json, *names: str) -> str | None:
    """The first of ``names`` whose value in ``data`` is a non-empty string."""
    for name in names:
        value = as_str(data.get(name))
        if value:
            return value
    return None


def hash_ok(value: object) -> str | None:
    """A ``sha-256-64:`` hash, or None for anything else."""
    return value if isinstance(value, str) and HASH_RE.fullmatch(value) else None


def parse_line(line: str) -> Json | None:
    """One JSON-lines record, or None if it is not a JSON object."""
    try:
        return as_dict(json.loads(line))
    except ValueError:
        return None


def merge_records(records: list[Json]) -> Json:
    """Prefer the later store for each field and the latest switch as a pair."""
    merged: Json = {}
    for rec in records:
        merged.update(rec)
    switches = [
        (at, rec.get("switch_model"))
        for rec in records
        if isinstance(at := rec.get("switch_at"), float)
    ]
    if switches:
        merged["switch_at"], merged["switch_model"] = max(switches, key=lambda s: s[0])
    return merged


def rec_ts(rec: Json) -> float:
    """A stored record's timestamp (our own store: trusted to be a number)."""
    ts = rec.get("ts", 0)
    return cast("float", ts)  # pragma: no mutate -- a runtime no-op


class AttributionError(Exception):
    """A plausible child committer could not be identified safely."""


def without(rec: Json, drop: Mapping[str, object]) -> Json:
    """A record without the keys of ``drop``."""
    return {k: v for k, v in rec.items() if k not in drop}
