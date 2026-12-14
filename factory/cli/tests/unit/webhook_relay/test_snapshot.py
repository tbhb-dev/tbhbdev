# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for stored snapshots and the uncovered-interval rule."""

from datetime import UTC, datetime, timedelta

import pytest

from tbhbdev.webhook_relay.relay import Delivery, RelayLog
from tbhbdev.webhook_relay.snapshot import (
    Repository,
    Snapshot,
    requires_fresh_snapshot,
)

T0 = datetime(2027, 1, 15, 8, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(seconds=600)
ACCESS = ("tbhb-dev/public", "tbhb-dev/secret")


class _History:
    def __init__(self, *seconds: int) -> None:
        self._deliveries = [
            Delivery(f"g{s}", "push", T0 + timedelta(seconds=s), 200) for s in seconds
        ]

    def list_deliveries(self) -> list[Delivery]:
        return self._deliveries

    def redeliver(self, guid: str) -> None:
        raise AssertionError(guid)


def _snapshot(taken: int, *repos: Repository) -> Snapshot:
    stored = repos or (
        Repository("tbhb-dev/public", private=False),
        Repository("TBHB-dev/Secret", private=True),
    )
    return Snapshot(T0 + timedelta(seconds=taken), stored, {"p": ("a#1", "a#2")})


def test_snapshot_keeps_plan_membership_in_rank_order() -> None:
    plans = {"p": ("a#3", "a#1", "a#2")}
    assert Snapshot(T0, (), plans).plans["p"] == ("a#3", "a#1", "a#2")


def test_snapshot_refuses_a_repeated_plan_member() -> None:
    with pytest.raises(ValueError, match="plan p lists an issue more than once"):
        Snapshot(T0, (), {"p": ("a#1", "a#1")})


def test_snapshot_covers_private_repositories_only_when_stored() -> None:
    assert _snapshot(0).covers(ACCESS)
    public_only = _snapshot(0, Repository("tbhb-dev/public", private=False))
    assert not public_only.covers(ACCESS)


def test_live_connection_has_no_uncovered_interval() -> None:
    log = RelayLog(T0)
    assert not requires_fresh_snapshot(log, _History(), None, ACCESS, now=T0)


def test_history_reaching_the_last_heartbeat_covers_the_interval() -> None:
    log = RelayLog(T0)
    reaching = _History(0, 100)
    assert not requires_fresh_snapshot(log, reaching, None, ACCESS, now=NOW)


def test_history_starting_after_the_heartbeat_leaves_an_uncovered_interval() -> None:
    log = RelayLog(T0)
    short = _History(100, 200)
    assert requires_fresh_snapshot(log, short, None, ACCESS, now=NOW)
    assert requires_fresh_snapshot(log, _History(), None, ACCESS, now=NOW)


def test_snapshot_taken_before_the_interval_ended_is_not_fresh() -> None:
    log = RelayLog(T0)
    short = _History(100)
    stale = _snapshot(599)
    assert requires_fresh_snapshot(log, short, stale, ACCESS, now=NOW)


def test_snapshot_taken_after_the_interval_covers_it() -> None:
    log = RelayLog(T0)
    short = _History(100)
    assert not requires_fresh_snapshot(log, short, _snapshot(600), ACCESS, now=NOW)


def test_fresh_snapshot_missing_a_private_repository_does_not_cover() -> None:
    log = RelayLog(T0)
    short = _History(100)
    public_only = _snapshot(601, Repository("tbhb-dev/public", private=False))
    assert requires_fresh_snapshot(log, short, public_only, ACCESS, now=NOW)
