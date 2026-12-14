"""Name each UTC timestamp format and parse or compare UTC instants."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import timedelta


def utc_z(moment: datetime) -> str:
    """MOMENT in UTC to the second with a ``Z`` suffix: ``2027-01-15T08:00:00Z``."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_offset_now() -> str:
    """The current UTC time to the second with a ``+00:00`` offset."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def utc_compact(moment: datetime) -> str:
    """MOMENT in UTC as a name-safe stamp to the second: ``20270115T080000Z``."""
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def utc_compact_micro(moment: datetime) -> str:
    """MOMENT in UTC as a name-safe stamp to the microsecond."""
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def parse_utc(text: str) -> datetime:
    """Parse an ISO-8601 timestamp with an explicit offset into UTC."""
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        msg = f"timestamp has no timezone: {text!r}"
        raise ValueError(msg)
    return parsed.astimezone(UTC)


def older_than(moment: datetime, max_age: timedelta, *, now: datetime) -> bool:
    """Return whether MOMENT is strictly more than MAX_AGE before NOW."""
    return (now.astimezone(UTC) - moment.astimezone(UTC)) > max_age
