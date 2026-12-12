# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Load, swap and memory pressure on this host, and whether it holds new runs."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tbhbdev.agent.decisions.limits import Reading
    from tbhbdev.agent.model import Host


@dataclass(frozen=True)
class Pressure:
    """The pressure record; HELD when load, swap or memory is past the host's limit."""

    load_per_core: float
    swap_used_percent: float
    memory_available_kib: int
    held: bool


def read(host: Host, found: Reading) -> Pressure:
    """The pressure of FOUND against HOST's limits. Nothing else holds a host."""
    limit = found.cpus if host.load_limit is None else host.load_limit
    swap = 100 * found.swap_used / found.swap_total if found.swap_total else 0.0
    memory = 100 * found.memory_available / found.memory_total
    held = (
        found.load >= limit
        or swap > host.max_swap_used_percent
        or memory < host.min_memory_available_percent
    )
    return Pressure(
        round(found.load / found.cpus, 2), round(swap, 1), found.memory_available, held
    )
