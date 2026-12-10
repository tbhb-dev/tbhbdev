# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for identity records."""

import hashlib
from uuid import UUID

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tbhbdev.identity import records
from tbhbdev.testing.builders.identity import LAUNCH
lazy from tbhbdev.support.json import JSON


@settings(database=None)
@given(st.text())
def test_sha256_64_shape(raw: str) -> None:
    hashed = records.sha256_64(raw)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    assert hashed == f"sha-256-64:{digest[:16]}"
    assert records.HASH_RE.fullmatch(hashed)
    assert records.hx(hashed) == digest[:16]


def test_sha256_64_value_is_pinned() -> None:
    assert records.sha256_64("x") == "sha-256-64:2d711642b726b044"


def test_sha256_64_hashes_the_string_form() -> None:
    assert records.sha256_64(12) == records.sha256_64("12")


def test_format_run_references_preserves_entries_and_trailer_order() -> None:
    first = UUID("00000000-0000-0000-0000-000012345678")
    second = UUID("00000000-0000-0000-0000-00009abcdef0")
    name = "!" + "A" * 53 + " / overflow"

    entries, trailers = records.format_run_references(
        [(first, name), "Unresolved / keep verbatim", (second, "!!!")],
        include_identity=True,
    )

    assert entries == [
        {"id": str(first), "name": name, "slug": "a" * 53 + "-12345678"},
        "Unresolved / keep verbatim",
        {"id": str(second), "name": "!!!", "slug": "9abcdef0"},
    ]
    assert trailers == [
        f"Run: run={records.sha256_64(first)}",
        f"Run: run={records.sha256_64(second)}",
    ]


def test_format_run_references_omits_entries_for_restricted_destinations() -> None:
    run_id = UUID("00000000-0000-0000-0000-000012345678")

    entries, trailers = records.format_run_references(
        ["Unresolved", (run_id, "Private run")], include_identity=False
    )

    assert entries == []
    assert trailers == [f"Run: run={records.sha256_64(run_id)}"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("x", "x"), ("", None), (None, None), (3, None), (["x"], None)],
)
def test_as_str(value: object, expected: str | None) -> None:
    assert records.as_str(value) == expected


def test_as_dict() -> None:
    assert records.as_dict({"a": 1}) == {"a": 1}
    assert records.as_dict({}) == {}
    assert records.as_dict([1]) is None
    assert records.as_dict("x") is None


def test_first_str_takes_first_nonempty_string() -> None:
    data: JSON = {"a": "", "b": 3, "c": "yes", "d": "later"}
    assert records.first_str(data, "a", "b", "c", "d") == "yes"
    assert records.first_str(data, "a", "b", "missing") is None
    assert records.first_str(data) is None


def test_hash_ok() -> None:
    assert records.hash_ok(LAUNCH) == LAUNCH
    assert records.hash_ok(LAUNCH + "0") is None
    assert records.hash_ok("x" + LAUNCH) is None
    assert records.hash_ok(None) is None


def test_parse_line_accepts_only_json_objects() -> None:
    assert records.parse_line('{"a": 1}') == {"a": 1}
    assert records.parse_line("[1]") is None
    assert records.parse_line("nope") is None
    assert records.parse_line("") is None
