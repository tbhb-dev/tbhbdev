# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Load, swap and memory pressure on this host, and whether the launcher holds it."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from tbhbdev.agent.decisions import limits

if TYPE_CHECKING:
    from tbhbdev.agent.decisions.limits import Reading
    from tbhbdev.agent.model import Host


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


def read(host: Host, found: Reading, memory_mib: int, recent: int) -> Pressure:
    """FOUND as the launcher judges it for HOST; nothing else decides HELD."""
    decision = limits.judge(host, found, memory_mib, recent=recent, ignore=False)
    swap = 100 * found.swap_used / found.swap_total if found.swap_total else 0.0
    return Pressure(
        round(found.load / found.cpus, 2),
        round(swap, 1),
        found.memory_available,
        decision.refuse,
        decision.message,
    )
