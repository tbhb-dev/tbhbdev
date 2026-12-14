# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Contract for exclusive, time-limited claims on keys."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from datetime import datetime, timedelta
    from uuid import UUID


@dataclass(frozen=True)
class Lease:
    """A claim with its unique token and exclusive expiry time."""

    key: str
    token: UUID
    expires_at: datetime


class LeaseStore(Protocol):
    """A store that acquires and releases leases atomically."""

    def try_acquire(self, key: str, *, now: datetime, ttl: timedelta) -> Lease | None:
        """Claim KEY unless it has an unexpired lease at NOW.

        Pass an aware datetime and a positive TTL. The lease expires after that
        amount of elapsed time.
        """

    def release(self, lease: Lease) -> bool:
        """Remove LEASE and report whether it was still the stored claim."""
