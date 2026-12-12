# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the pressure reading that holds a host."""

import pytest

from tbhbdev.agent.decisions.limits import Reading
from tbhbdev.agent.model import OS, Host
from tbhbdev.host import pressure

HOST = Host("box", OS.LINUX, "sh", "a", ("a",))  # 4 cores, swap <= 80%, memory >= 20%


def reading(
    *,
    load: float = 1.0,
    available: int = 800,
    swap_used: int = 0,
    swap_total: int = 100,
) -> Reading:
    return Reading(load, 4, 1000, available, swap_total, swap_used, None)


@pytest.mark.parametrize(
    ("changes", "held"),
    [
        ({}, False),
        ({"load": 3.9}, False),
        ({"load": 4.0}, True),
        ({"swap_used": 80}, False),
        ({"swap_used": 81}, True),
        ({"swap_total": 0}, False),
        ({"available": 200}, False),
        ({"available": 199}, True),
    ],
)
def test_one_reading_past_its_limit_holds(
    changes: dict[str, float], held: bool
) -> None:
    assert pressure.read(HOST, reading(**changes)).held is held  # type: ignore[arg-type]


def test_the_record_has_load_per_core_swap_and_available_memory() -> None:
    found = pressure.read(HOST, reading(load=2.0, available=500, swap_used=25))
    assert found == pressure.Pressure(0.5, 25.0, 500, held=False)


def test_a_configured_load_limit_replaces_the_core_count() -> None:
    limited = Host("box", OS.LINUX, "sh", "a", ("a",), load_limit=2)
    assert pressure.read(limited, reading(load=2.0)).held
