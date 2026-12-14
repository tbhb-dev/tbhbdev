# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Stored snapshots that cover what the delivery history cannot.

GitHub lists recent app hook deliveries, so a reconnect can repair the gaps it
can see. It cannot see an event that GitHub never logged. An interval the
history does not reach needs a snapshot taken after the interval ended, and
that snapshot must cover every repository the app can read, private ones too.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from datetime import datetime

    from tbhbdev.webhook_relay.relay import DeliveryHistory, RelayLog


@dataclass(frozen=True)
class Repository:
    """One repository in a snapshot, with whether it is private."""

    name: str
    private: bool


@dataclass(frozen=True)
class Snapshot:
    """The repositories and the ordered Plan membership at one moment.

    A Plan maps to its issue addresses in rank order. A repeated address would
    leave its rank ambiguous, so the snapshot refuses it.
    """

    taken_at: datetime
    repositories: tuple[Repository, ...]
    plans: Mapping[str, tuple[str, ...]]

    def __post_init__(self) -> None:
        for plan, members in self.plans.items():
            if len(set(members)) != len(members):
                msg = f"plan {plan} lists an issue more than once"
                raise ValueError(msg)

    def covers(self, access: Collection[str]) -> bool:
        """Whether every repository in ACCESS, private ones included, is stored."""
        stored = {r.name.casefold() for r in self.repositories}
        return all(name.casefold() in stored for name in access)


def requires_fresh_snapshot(
    log: RelayLog,
    history: DeliveryHistory,
    stored: Snapshot | None,
    access: Collection[str],
    *,
    now: datetime,
) -> bool:
    """Whether the lost interval needs a snapshot taken after it.

    The interval runs from the last heartbeat to NOW. The delivery history
    covers it when the history reaches back to the last heartbeat. Otherwise
    only STORED covers it, and only when it was taken at or after NOW and holds
    every repository in ACCESS. A connection that is still alive has no
    interval.
    """
    if not log.connection_lost(now):
        return False
    deliveries = history.list_deliveries()
    if deliveries and min(d.delivered_at for d in deliveries) <= log.heartbeat_at:
        return False
    return stored is None or stored.taken_at < now or not stored.covers(access)
