# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Integration tests for file-backed versioned state storage."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.support.state_files import FileStateStore
from tbhbdev.support.state_store import StaleVersionError, StateRecord, StateStore

if TYPE_CHECKING:
    from pathlib import Path


def test_file_state_store_saves_loads_and_preserves_file_on_stale_version(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    store: StateStore = FileStateStore(root)
    assert store.load("job") is None

    first = store.save("job", {"step": 1})
    assert first == StateRecord(version=1, data={"step": 1})
    assert store.load("job") == first

    second = store.save("job", {"step": 2}, expected_version=1)
    assert second == StateRecord(version=2, data={"step": 2})

    state_file = root / "job.json"
    raw_before = state_file.read_text(encoding="utf-8")

    with pytest.raises(StaleVersionError) as stale:
        store.save("job", {"step": 99}, expected_version=1)
    assert stale.value.key == "job"
    assert stale.value.expected == 1
    assert stale.value.actual == 2
    assert state_file.read_text(encoding="utf-8") == raw_before
    assert store.load("job") == second

    with pytest.raises(StaleVersionError) as missing:
        store.save("fresh", {"step": 1}, expected_version=1)
    assert missing.value.key == "fresh"
    assert missing.value.expected == 1
    assert missing.value.actual == 0
    assert not (root / "fresh.json").exists()


@pytest.mark.parametrize("bad_key", ["", "../escape", ".hidden", "a/b", "a..b"])
def test_file_state_store_rejects_invalid_keys(tmp_path: Path, bad_key: str) -> None:
    store = FileStateStore(tmp_path / "state")
    with pytest.raises(ValueError, match="invalid state key"):
        store.load(bad_key)
    with pytest.raises(ValueError, match="invalid state key"):
        store.save(bad_key, {})


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        '{"version": true, "data": {}}',
        '{"version": 0, "data": {}}',
        '{"version": 1, "data": []}',
    ],
)
def test_file_state_store_rejects_corrupt_records(tmp_path: Path, raw: str) -> None:
    root = tmp_path / "state"
    root.mkdir()
    (root / "bad.json").write_text(raw, encoding="utf-8")
    store = FileStateStore(root)
    with pytest.raises(ValueError, match="invalid state"):
        store.load("bad")
