"""Tests for the named UTC timestamp formats."""

from datetime import UTC, datetime, timedelta, timezone, tzinfo
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tbhbdev.support import timestamps

if TYPE_CHECKING:
    import pytest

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


def test_utc_offset_now_pins_the_offset(monkeypatch: pytest.MonkeyPatch) -> None:

    def now(_tz: tzinfo | None) -> datetime:
        return INSTANT

    frozen = SimpleNamespace(now=now)
    monkeypatch.setattr(timestamps, "datetime", frozen)
    assert timestamps.utc_offset_now() == "2027-01-15T08:00:00+00:00"
