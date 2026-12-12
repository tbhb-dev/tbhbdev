# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Load, swap and memory pressure on this host, and whether the launcher holds it."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tbhbdev.agent.decisions.limits import Decision, Reading


@dataclass(frozen=True)
class Pressure:
    """The probe's numbers and the launcher's decision on them.

    HELD is whether admission refuses a launch on these numbers; MESSAGE is the
    launcher's own wording, empty when nothing is wrong.
    """

    load_per_core: float
    swap_used_percent: float
    memory_available_kib: int
    held: bool
    message: str = ""


def read(found: Reading, decision: Decision) -> Pressure:
    """FOUND with the launcher's DECISION on it; nothing else decides HELD."""
    swap = 100 * found.swap_used / found.swap_total if found.swap_total else 0.0
    return Pressure(
        round(found.load / found.cpus, 2),
        round(swap, 1),
        found.memory_available,
        decision.refuse,
        decision.message,
    )
