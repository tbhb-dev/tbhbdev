"""Tests for `tbhbdev.testing.files`."""

from typing import TYPE_CHECKING

from tbhbdev.testing import files

if TYPE_CHECKING:
    from pathlib import Path


def test_read_jsonl_parses_one_value_per_line(tmp_path: Path) -> None:
    log = tmp_path / "calls.jsonl"
    log.write_text('{"a": 1}\n["b", 2]\n')

    assert files.read_jsonl(log) == [{"a": 1}, ["b", 2]]


def test_read_jsonl_returns_empty_list_for_missing_file(tmp_path: Path) -> None:
    assert files.read_jsonl(tmp_path / "absent.jsonl") == []
