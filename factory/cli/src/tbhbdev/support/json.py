# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""JSON objects and decoded JSON values, and helpers that narrow parsed JSON.

Every ``as_*`` helper returns None for a value of the wrong shape. None of them
raises.
"""

from typing import cast

type JSON = dict[str, object]
type JSONValue = (
    dict[str, JSONValue] | list[JSONValue] | str | int | float | bool | None
)
type Json = dict[str, object]


def as_str(value: object) -> str | None:
    """The value if it is a non-empty string, else None. Never raises."""
    return value if isinstance(value, str) and value else None


def as_dict(value: object) -> Json | None:
    """The value if it is a JSON object, else None. Never raises."""
    if isinstance(value, dict):
        return cast("Json", value)  # pragma: no mutate -- a runtime no-op
    return None
