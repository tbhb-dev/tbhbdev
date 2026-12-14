# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for the pure state store contract and in-memory fake."""

import pytest

from tbhbdev.support.state_store import StaleVersionError, StateRecord, StateStore
from tbhbdev.testing.fakes.state_store import FakeStateStore


def test_fake_state_store_round_trips_and_isolates_copies() -> None:
    store: StateStore = FakeStateStore()
    assert store.load("missing") is None

    payload: dict[str, object] = {"nested": [1]}
    saved = store.save("job", payload)
    assert saved == StateRecord(version=1, data={"nested": [1]})

    payload["nested"] = [2]
    loaded = store.load("job")
    assert loaded == StateRecord(version=1, data={"nested": [1]})
    assert loaded is not None
    loaded.data["extra"] = True
    assert store.load("job") == StateRecord(version=1, data={"nested": [1]})


def test_fake_state_store_enforces_expected_version() -> None:
    store: StateStore = FakeStateStore()
    store.save("job", {"step": 1})
    updated = store.save("job", {"step": 2}, expected_version=1)
    assert updated == StateRecord(version=2, data={"step": 2})

    with pytest.raises(StaleVersionError, match="stale version") as stale:
        store.save("job", {"step": 3}, expected_version=0)
    assert stale.value.key == "job"
    assert stale.value.expected == 0
    assert stale.value.actual == 2
    assert store.load("job") == StateRecord(version=2, data={"step": 2})

    with pytest.raises(StaleVersionError) as missing:
        store.save("other", {"step": 1}, expected_version=1)
    assert missing.value.key == "other"
    assert missing.value.expected == 1
    assert missing.value.actual == 0
    assert store.load("other") is None
