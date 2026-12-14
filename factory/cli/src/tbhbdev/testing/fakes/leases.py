# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""In-memory implementation of the lease store contract."""

from datetime import UTC, timedelta
from threading import Lock
from typing import TYPE_CHECKING
from uuid import uuid4

from tbhbdev.support.leases import Lease

if TYPE_CHECKING:
    from datetime import datetime


class FakeLeaseStore:
    """Serialize lease changes in memory, using the caller's clock."""

    def __init__(self) -> None:
        self._leases: dict[str, Lease] = {}
        self._lock = Lock()

    def try_acquire(self, key: str, *, now: datetime, ttl: timedelta) -> Lease | None:
        """Claim KEY unless its stored lease expires after NOW."""
        if ttl <= timedelta():
            message = "lease TTL must be positive"
            raise ValueError(message)
        now = now.astimezone(UTC)
        with self._lock:
            current = self._leases.get(key)
            if current is not None and now < current.expires_at:
                return None
            lease = Lease(key, uuid4(), now + ttl)
            self._leases[key] = lease
            return lease

    def release(self, lease: Lease) -> bool:
        """Release the claim if its token still matches."""
        with self._lock:
            if self._leases.get(lease.key) != lease:
                return False
            del self._leases[lease.key]
            return True
