"""Tests for the named UTC timestamp formats."""

import re
from datetime import UTC, datetime, timedelta, timezone

from tbhbdev.support import timestamps

INSTANT = datetime(2027, 1, 15, 8, 0, 0, 123456, tzinfo=UTC)
OFFSET_INSTANT = INSTANT.astimezone(timezone(timedelta(hours=-5)))


def test_utc_z_pins_the_z_suffix() -> None:
    assert timestamps.utc_z(INSTANT) == "2027-01-15T08:00:00Z"
    assert timestamps.utc_z(OFFSET_INSTANT) == "2027-01-15T08:00:00Z"


def test_utc_compact_pins_the_stamp() -> None:
    assert timestamps.utc_compact(INSTANT) == "20270115T080000Z"
    assert timestamps.utc_compact(OFFSET_INSTANT) == "20270115T080000Z"


def test_utc_compact_micro_pins_the_stamp() -> None:
    assert timestamps.utc_compact_micro(INSTANT) == "20270115T080000123456Z"
    assert timestamps.utc_compact_micro(OFFSET_INSTANT) == "20270115T080000123456Z"


def test_utc_offset_now_pins_the_offset() -> None:
    before = datetime.now(UTC).replace(microsecond=0)
    stamp = timestamps.utc_offset_now()
    after = datetime.now(UTC)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00", stamp)
    assert before <= datetime.fromisoformat(stamp) <= after
