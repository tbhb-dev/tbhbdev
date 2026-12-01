# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Checks K11 and K22, run over the repository and the model kit.

Both only read files; the loop is never run. K22 reads the kit's
`analysis/fmea.json` (`{"failure_modes": [{"id": NAME}, ...]}`) and
`tests/expected-fails.txt` (one seeded-weakness config name per line, `#` for
comments).
"""

import json
from typing import TYPE_CHECKING

from tbhbdev.loop_conform import result

if TYPE_CHECKING:
    from pathlib import Path

# File suffixes and names of the scheduler files: `launchd` plists, systemd units
# and timers, and cron entries.
SCHEDULER_SUFFIXES = frozenset({".plist", ".service", ".timer", ".cron"})
SCHEDULER_PARTS = frozenset({"crontab", "cron.d"})


def is_scheduler_file(path: Path, repo: Path) -> bool:
    parts = path.relative_to(repo).parts
    if ".git" in parts:
        return False
    return path.suffix in SCHEDULER_SUFFIXES or bool(SCHEDULER_PARTS & set(parts))


def k11(repo: Path, loop: str) -> result.Result:
    """K11: no `launchd` plist, cron entry or service unit in REPO calls LOOP."""
    hits = [
        str(path.relative_to(repo))
        for path in sorted(repo.rglob("*"))
        if path.is_file()
        and is_scheduler_file(path, repo)
        and loop in path.read_text("utf-8", errors="replace")
    ]
    if hits:
        return result.Result("FAIL", f"{loop} is called by {', '.join(hits)}")
    return result.Result("PASS", "no scheduler file calls the loop")


def k22(kit: Path) -> result.Result:
    """K22: each seeded-weakness config and failure mode has a test of that name."""
    modes = json.loads((kit / "analysis/fmea.json").read_text("utf-8"))
    names = [mode["id"] for mode in modes["failure_modes"]]
    lines = (kit / "tests/expected-fails.txt").read_text("utf-8").splitlines()
    names.extend(line.strip() for line in lines if line.strip() and line[0] != "#")
    tests = {
        path.name.partition(".")[0]
        for path in (kit / "tests").iterdir()
        if path.is_file() and path.name != "expected-fails.txt"
    }
    missing = [name for name in names if name not in tests]
    if missing:
        return result.Result("FAIL", f"no test named {', '.join(missing)}")
    return result.Result("PASS", "every failure mode and weakness has a test")
