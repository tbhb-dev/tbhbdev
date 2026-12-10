# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Vet pull request attribution with the packaged CUE schema."""

from typing import TYPE_CHECKING

from tbhbdev.pull_request import schema_vet

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from tbhbdev.support.json import JSON

NEEDS_PART = "needs a part from {}"


def value_record(value: str) -> JSON:
    """The schema record of a trailer value: its kind, blob count and pairs."""
    kind, *tokens = value.split()
    blobs = [token for token in tokens if "=" in token]
    pairs = (pair.partition("=") for pair in (blobs[0] if blobs else "").split(";"))
    return {
        "kind": kind,
        "blob_count": len(blobs),
        "attributes": [{"key": key, "value": text} for key, _, text in pairs],
    }


def vet_inputs(found: Sequence[tuple[str, str]], posting: str | None) -> None:
    """Refuse a collected trailer or posting value the schema rejects.

    Raises:
        SystemExit: A value is malformed, or the evaluator is unavailable.
    """
    if not found and posting is None:
        return
    record: JSON = {
        "schema": 1,
        "commits": [{"key": key, "value": value_record(v)} for key, v in found],
        "posting": None if posting is None else value_record(posting),
    }
    values = [value for _, value in found]
    errors = []
    for path, message in schema_vet.vet(record, "#PRAttributionInputs"):
        where = (
            posting
            if path[0] == "posting"
            else values[int(path[1])]
            if path[0] == "commits"
            else None
        )
        errors.append(f"{where}: {'.'.join(path)}: {message}")
    if errors:
        raise SystemExit("invalid LLM trailer: " + "; ".join(errors))


def vet_rendered(
    lines: Sequence[tuple[str, str]],
    parts: Sequence[str],
    resolvable: Collection[tuple[str, ...]],
) -> None:
    """Refuse an attribution line with no valid part or no commit or run.

    ``lines`` holds the (key, value) of each rendered LLM trailer and
    ``resolvable`` the identity keys of the branch commits and the recorded
    runs.

    Raises:
        SystemExit: A line has no ``part`` from ``parts``, or its identity is
            not in ``resolvable``, or the evaluator is unavailable.
    """
    if not lines:
        return
    record: JSON = {
        "schema": 1,
        "resolvable": [list(key) for key in resolvable],
        "trailers": [{"key": key, "value": value_record(v)} for key, v in lines],
    }
    needs_part = NEEDS_PART.format(", ".join(parts))
    reasons: dict[tuple[str, ...], str] = {
        ("_resolved",): "matches no commit or recorded run",
        ("_has_part",): needs_part,
        ("value", "_attributes", "part"): needs_part,
    }
    for path, message in schema_vet.vet(record, "#PRRenderedAttribution"):
        key, value = lines[int(path[1])]
        why = reasons.get(tuple(path[2:]), f"{'.'.join(path[2:])}: {message}")
        error = f"{key}: {value}: {why}"
        raise SystemExit(error)
