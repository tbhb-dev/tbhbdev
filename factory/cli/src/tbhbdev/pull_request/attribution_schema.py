# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Vet pull request attribution with the packaged CUE schema."""

from typing import TYPE_CHECKING

from tbhbdev.identity.trailers import PARTS, llm_trailers
from tbhbdev.pull_request import schema_vet

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from tbhbdev.support.json import JSON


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


def vet_rendered(body: str, resolvable: Collection[tuple[str, ...]]) -> None:
    """Refuse an attribution line with no valid part or no commit or run.

    ``resolvable`` holds the identity keys of the branch commits and the
    recorded runs.

    Raises:
        SystemExit: A line has no ``part`` from ``PARTS``, or its identity is
            not in ``resolvable``, or the evaluator is unavailable.
    """
    if not (lines := llm_trailers(body)):
        return
    record: JSON = {
        "schema": 1,
        "resolvable": [list(key) for key in resolvable],
        "trailers": [{"key": key, "value": value_record(v)} for key, v in lines],
    }
    for path, message in schema_vet.vet(record, "#PRRenderedAttribution"):
        key, value = lines[int(path[1])]
        match path[2:]:
            case ("_resolved",):
                why = "matches no commit or recorded run"
            case ("_has_part",) | ("value", "_attributes", "part"):
                why = f"needs a part from {', '.join(PARTS)}"
            case _:
                why = f"{'.'.join(path[2:])}: {message}"
        error = f"{key}: {value}: {why}"
        raise SystemExit(error)
