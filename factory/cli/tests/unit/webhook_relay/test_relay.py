# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# gazelle:include_pytest_conftest false

"""Tests for the ordered relay log and its gap repair."""

from datetime import UTC, datetime, timedelta

import pytest

from tbhbdev.webhook_relay.relay import Delivery, RelayLog, Repair

T0 = datetime(2027, 1, 15, 8, 0, 0, tzinfo=UTC)


def _delivery(guid: str, seconds: int, status: int = 200) -> Delivery:
    return Delivery(guid, "push", T0 + timedelta(seconds=seconds), status)


class _History:
    """A fake GitHub delivery history whose redelivery reaches the relay."""

    def __init__(self, log: RelayLog, deliveries: list[Delivery]) -> None:
        self._log = log
        self._deliveries = deliveries
        self.redelivered: list[str] = []

    def list_deliveries(self) -> list[Delivery]:
        return self._deliveries

    def redeliver(self, guid: str) -> None:
        self.redelivered.append(guid)
        stored = next(d for d in self._deliveries if d.guid == guid)
        self._log.append(Delivery(guid, stored.event, stored.delivered_at, 200))


def test_log_orders_deliveries_and_ignores_a_repeat_guid() -> None:
    log = RelayLog(T0)
    assert log.append(_delivery("b", 5))
    assert log.append(_delivery("a", 1))
    assert not log.append(_delivery("a", 1))
    assert [d.guid for d in log.entries] == ["a", "b"]


def test_connection_is_lost_only_after_30_seconds_without_heartbeat() -> None:
    log = RelayLog(T0)
    assert not log.connection_lost(T0 + timedelta(seconds=30))
    assert log.connection_lost(T0 + timedelta(seconds=31))
    log.heartbeat(T0 + timedelta(seconds=31))
    assert not log.connection_lost(T0 + timedelta(seconds=60))


def test_reconnect_finds_the_log_complete_after_redelivery() -> None:
    log = RelayLog(T0)
    sent = [_delivery("a", 1), _delivery("b", 2, 502), _delivery("c", 3)]
    log.append(sent[0])
    # The connection drops after "a": "b" failed at the hook, "c" was missed.
    now = T0 + timedelta(seconds=60)
    assert log.connection_lost(now)

    history = _History(log, sent)
    refreshed: list[str] = []
    repair = log.reconcile(history, lambda d: refreshed.append(d.guid), now=now)

    assert repair == Repair(missing=("b", "c"), redelivered=("b",))
    assert history.redelivered == ["b"]
    assert refreshed == ["b", "c"]
    assert [d.guid for d in log.entries] == ["a", "b", "c"]
    assert log.reconcile(history, lambda _d: None, now=now) == Repair((), ())


def test_delivery_inside_the_hydration_window_is_deferred_then_repaired() -> None:
    log = RelayLog(T0)
    live = _delivery("live", 10)
    history = _History(log, [live])
    inside = live.delivered_at + timedelta(seconds=1)
    first = log.reconcile(history, lambda _d: None, now=inside)
    assert first == Repair((), (), deferred=("live",))
    edge = live.delivered_at + timedelta(seconds=2)
    second = log.reconcile(history, lambda _d: None, now=edge)
    assert second.missing == ("live",)
    assert second.deferred == ()
    assert [d.guid for d in log.entries] == ["live"]


def test_failed_refresh_leaves_the_gap_for_the_next_pass() -> None:
    log = RelayLog(T0)
    sent = [_delivery("a", 1), _delivery("b", 2, 502)]
    history = _History(log, sent)
    now = T0 + timedelta(seconds=60)

    def broken(_d: Delivery) -> None:
        msg = "GitHub is down"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="down"):
        log.reconcile(history, broken, now=now)
    assert log.entries == ()
    assert history.redelivered == []

    refreshed: list[str] = []
    repair = log.reconcile(history, lambda d: refreshed.append(d.guid), now=now)
    assert repair == Repair(missing=("a", "b"), redelivered=("b",))
    assert refreshed == ["a", "b"]
    assert [d.guid for d in log.entries] == ["a", "b"]
