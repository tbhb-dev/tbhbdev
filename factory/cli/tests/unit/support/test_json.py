# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the JSON narrowing helpers."""

import pytest

from tbhbdev.support import json as support_json


@pytest.mark.parametrize(
    ("value", "expected"),
    [("x", "x"), ("", None), (None, None), (3, None), (["x"], None)],
)
def test_as_str(value: object, expected: str | None) -> None:
    assert support_json.as_str(value) == expected


def test_as_dict_returns_the_object() -> None:
    data = {"a": 1}
    assert support_json.as_dict(data) is data
    assert support_json.as_dict({}) == {}


@pytest.mark.parametrize("value", [[1], "x", 3, None, ("a", 1)])
def test_as_dict_returns_none_for_a_non_object(value: object) -> None:
    assert support_json.as_dict(value) is None
