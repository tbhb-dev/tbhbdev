# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the pressure reading that holds a host."""

import pytest

from tbhbdev.agent.decisions.limits import Reading, judge
from tbhbdev.agent.model import OS, Host
from tbhbdev.host import pressure

HOST = Host("box", OS.LINUX, "sh", "a", ("a",))  # 4 cores, swap <= 80%, memory >= 20%


def reading(
    *,
    load: float = 1.0,
    available: int = 800,
    swap_used: int = 0,
    swap_total: int = 100,
    pressure: float | None = None,
) -> Reading:
    return Reading(load, 4, 1000, available, swap_total, swap_used, pressure)


def read(found: Reading, host: Host = HOST) -> pressure.Pressure:
    return pressure.read(found, judge(host, found, 0, recent=0, ignore=False))


@pytest.mark.parametrize(
    ("changes", "held"),
    [
        ({}, False),
        ({"load": 3.9}, False),
        ({"load": 4.0}, True),
        ({"swap_used": 80}, False),
        ({"swap_used": 81}, True),  # no pressure reading: swap fill refuses
        ({"swap_used": 81, "pressure": 0.0}, False),  # known pressure: it warns
        ({"swap_total": 0}, False),
        ({"available": 200}, False),
        ({"available": 199}, True),
        ({"pressure": 10.0}, True),
        ({"pressure": 10.0, "swap_used": 0}, True),
        ({"pressure": 0.0, "swap_used": 100}, False),
    ],
)
def test_the_hold_is_the_launchers_decision(
    changes: dict[str, float], held: bool
) -> None:
    assert read(reading(**changes)).held is held  # type: ignore[arg-type]


def test_the_record_has_load_per_core_swap_and_available_memory() -> None:
    found = read(reading(load=2.0, available=500, swap_used=25))
    assert found == pressure.Pressure(0.5, 25.0, 500, held=False)


def test_a_held_record_carries_the_launchers_message() -> None:
    assert "load 4 >= limit 4" in read(reading(load=4.0)).message


def test_a_configured_load_limit_replaces_the_core_count() -> None:
    limited = Host("box", OS.LINUX, "sh", "a", ("a",), load_limit=2)
    assert read(reading(load=2.0), limited).held
