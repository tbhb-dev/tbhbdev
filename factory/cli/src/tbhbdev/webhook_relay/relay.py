# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""An ordered log of webhook deliveries that repairs gaps after a reconnect.

GitHub lists recent app hook deliveries, so the log can reconcile against them.
It cannot detect an event that GitHub never logged.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Protocol

from tbhbdev.support.timestamps import older_than

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

HEARTBEAT_TIMEOUT = timedelta(seconds=30)
HYDRATION_WINDOW = timedelta(seconds=2)
SUCCESS_CLASS = 2


@dataclass(frozen=True)
class Delivery:
    """One webhook delivery, keyed by the GUID that a redelivery keeps."""

    guid: str
    event: str
    delivered_at: datetime
    status_code: int

    @property
    def failed(self) -> bool:
        """Whether GitHub saw a non-2xx answer for this delivery."""
        return self.status_code // 100 != SUCCESS_CLASS


class DeliveryHistory(Protocol):
    """The app's recent hook deliveries at GitHub."""

    def list_deliveries(self) -> Sequence[Delivery]: ...

    def redeliver(self, guid: str) -> None: ...


@dataclass(frozen=True)
class Repair:
    """What one reconciliation found and did."""

    missing: tuple[str, ...]
    redelivered: tuple[str, ...]
    deferred: tuple[str, ...] = ()


class RelayLog:
    """Deliveries in delivery order, with the time of the last heartbeat."""

    def __init__(self, heartbeat_at: datetime) -> None:
        self._entries: dict[str, Delivery] = {}
        self._heartbeat_at = heartbeat_at

    @property
    def entries(self) -> tuple[Delivery, ...]:
        """The logged deliveries ordered by delivery time, then GUID."""
        return tuple(
            sorted(self._entries.values(), key=lambda d: (d.delivered_at, d.guid))
        )

    @property
    def heartbeat_at(self) -> datetime:
        """When the connection was last known alive."""
        return self._heartbeat_at

    def append(self, delivery: Delivery) -> bool:
        """Log DELIVERY and return whether it was new; a repeat GUID is ignored."""
        if delivery.guid in self._entries:
            return False
        self._entries[delivery.guid] = delivery
        return True

    def heartbeat(self, now: datetime) -> None:
        """Record that the connection was alive at NOW."""
        self._heartbeat_at = now

    def connection_lost(self, now: datetime) -> bool:
        """Whether more than 30 seconds passed without a heartbeat."""
        return older_than(self._heartbeat_at, HEARTBEAT_TIMEOUT, now=now)

    def reconcile(
        self,
        history: DeliveryHistory,
        refresh: Callable[[Delivery], None],
        *,
        now: datetime,
    ) -> Repair:
        """Repair the log from HISTORY after a reconnect.

        A delivery newer than the hydration window may still be arriving live,
        so it is not a gap yet. It is reported as deferred, and the caller must
        reconcile again once the window has passed. Each gap refreshes its rows
        through REFRESH before the log records it, so a refresh that raises
        leaves the gap for the next pass. A failed gap is redelivered and logs
        when the redelivery arrives; any other gap logs after its refresh.
        """
        window_start = now - HYDRATION_WINDOW
        unseen = [d for d in history.list_deliveries() if d.guid not in self._entries]
        gaps = [d for d in unseen if d.delivered_at <= window_start]
        deferred = tuple(d.guid for d in unseen if d.delivered_at > window_start)
        redelivered: list[str] = []
        for gap in gaps:
            refresh(gap)
            if gap.failed:
                history.redeliver(gap.guid)
                redelivered.append(gap.guid)
            else:
                self.append(gap)
        return Repair(
            missing=tuple(g.guid for g in gaps),
            redelivered=tuple(redelivered),
            deferred=deferred,
        )
