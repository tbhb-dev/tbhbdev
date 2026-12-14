# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for JSON encoding and decoding helpers."""

import pytest

from tbhbdev.support import json as support_json


def test_canonical_is_compact_sorted_and_utf8() -> None:
    encoded = support_json.canonical({"b": 1, "a": "café"})
    assert encoded == '{"a":"café","b":1}'


def test_canonical_rejects_nan() -> None:
    with pytest.raises(ValueError, match="Out of range float values"):
        support_json.canonical({"bad": float("nan")})


def test_to_json_is_indented_sorted_and_newline_terminated() -> None:
    encoded = support_json.to_json({"b": [1, 2], "a": "café"})
    assert encoded == '{\n  "a": "café",\n  "b": [\n    1,\n    2\n  ]\n}\n'


def test_to_json_rejects_infinity() -> None:
    with pytest.raises(ValueError, match="Out of range float values"):
        support_json.to_json({"bad": float("inf")})


def test_from_json_round_trips_and_rejects_invalid_json() -> None:
    payload = {"b": [1, True, None], "a": "café"}
    assert support_json.from_json(support_json.canonical(payload)) == payload
    assert support_json.from_json(support_json.to_json(payload)) == payload
    with pytest.raises(ValueError, match="Expecting"):
        support_json.from_json("{")
