"""Name each UTC timestamp format the CLI writes."""

from datetime import UTC, datetime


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
