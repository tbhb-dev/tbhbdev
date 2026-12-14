# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for the in-memory lease store."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pytest

from tbhbdev.testing.fakes.leases import FakeLeaseStore

if TYPE_CHECKING:
    from tbhbdev.support.leases import LeaseStore

NOW = datetime(2027, 1, 1, tzinfo=UTC)
TTL = timedelta(minutes=1)


def test_live_lease_blocks_acquisition_until_release_or_expiry() -> None:
    store: LeaseStore = FakeLeaseStore()
    first = store.try_acquire("a", now=NOW, ttl=TTL)
    other = store.try_acquire("b", now=NOW, ttl=TTL)
    assert first is not None
    assert other is not None
    assert first.expires_at == NOW + TTL
    assert store.try_acquire("a", now=NOW, ttl=TTL) is None

    replacement = store.try_acquire("a", now=first.expires_at, ttl=TTL)
    assert replacement is not None
    assert not store.release(first)
    assert store.try_acquire("a", now=first.expires_at, ttl=TTL) is None
    assert store.release(replacement)
    assert not store.release(replacement)
    reacquired = store.try_acquire("a", now=first.expires_at, ttl=TTL)
    assert reacquired is not None
    assert not store.release(replacement)


def test_lease_lifetime_is_elapsed_time_across_offset_changes() -> None:
    store = FakeLeaseStore()
    timezone = ZoneInfo("America/New_York")
    now = datetime(2027, 3, 14, 1, 30, tzinfo=timezone)
    lease = store.try_acquire("a", now=now, ttl=timedelta(hours=2))
    assert lease is not None
    assert lease.expires_at.astimezone(UTC) == datetime(2027, 3, 14, 8, 30, tzinfo=UTC)


def test_try_acquire_rejects_nonpositive_lifetimes() -> None:
    store = FakeLeaseStore()
    with pytest.raises(ValueError, match="positive"):
        store.try_acquire("a", now=NOW, ttl=timedelta())
    assert store.try_acquire("a", now=NOW, ttl=TTL) is not None
