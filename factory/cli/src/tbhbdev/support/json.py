# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""JSON encoding, decoding, and narrowing helpers.

Every ``as_*`` helper returns None for a value of the wrong shape. None of them
raises.
"""

import json
from typing import cast

type JSON = dict[str, object]
type JSONValue = (
    dict[str, JSONValue] | list[JSONValue] | str | int | float | bool | None
)
type Json = dict[str, object]


def canonical(value: object) -> str:
    """Encode VALUE as compact, sorted-key JSON."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def to_json(value: object) -> str:
    """Encode VALUE as indented, sorted-key JSON with a trailing newline."""
    return (
        json.dumps(
            value,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    )


def from_json(text: str) -> JSONValue:
    """Decode JSON TEXT into a JSONValue."""
    return cast("JSONValue", json.loads(text))


def as_str(value: object) -> str | None:
    """The value if it is a non-empty string, else None. Never raises."""
    return value if isinstance(value, str) and value else None


def as_dict(value: object) -> Json | None:
    """The value if it is a JSON object, else None. Never raises."""
    if isinstance(value, dict):
        return cast("Json", value)  # pragma: no mutate -- a runtime no-op
    return None
