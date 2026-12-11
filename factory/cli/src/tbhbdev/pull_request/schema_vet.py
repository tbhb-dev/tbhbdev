# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Vet a pull request record with the pinned evaluator."""

from typing import TYPE_CHECKING

from tbhbdev import cue_runtime
from tbhbdev.content import pull_request as pr_schema

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON


def vet(record: JSON, definition: str) -> list[pr_schema.Refusal]:
    """The refusals of the schema's DEFINITION for a record.

    Raises:
        SystemExit: The evaluator or the schema is unavailable, or cue timed out.
    """
    try:
        cue = cue_runtime.resolve()
    except cue_runtime.CUEError as exc:
        message = f"pull request validation could not run: {exc}"
        raise SystemExit(message) from exc
    return pr_schema.vet(record, cue, definition)
