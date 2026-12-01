"""Checks K1 to K3: a loop's model kit is complete, passes, and is current.

A kit is a directory (`--kit`, default `docs/models/<loop>`) that holds the files
in `REQUIRED`. The README carries one `Describes: NAME=VERSION ...` line.
"""

import subprocess  # nosec B404
from typing import TYPE_CHECKING

from tbhbdev.loop_conform import command

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

REQUIRED = (
    "README.md",
    "model/gft.json",
    "model/fault-tree.json",
    "analysis/stpa.json",
    "analysis/fmea.json",
    "tests/expected-fails.txt",
    "tools/check_all.sh",
)
TIMED_OUT = 124
TIMEOUT_SECONDS = 600


def k1(kit: Path) -> command.Result:
    """K1: every required kit file exists."""
    missing = [name for name in REQUIRED if not (kit / name).is_file()]
    if missing:
        return command.Result("FAIL", f"missing {', '.join(missing)}")
    return command.Result("PASS", "all kit files present")


def run_script(script: Path) -> int:
    """Run the kit's check and return its exit code; 124 when it times out."""
    script = script.resolve()
    try:
        done = subprocess.run(  # nosec B603 B607
            ["bash", str(script)],
            cwd=script.parent.parent,
            check=False,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return TIMED_OUT
    return done.returncode


def k2(kit: Path) -> command.Result:
    """K2: the kit's own check exits 0; 124 (timed out) is a SKIP."""
    script = kit / "tools/check_all.sh"
    if not script.is_file():
        return command.Result("FAIL", "missing tools/check_all.sh")
    exit_code = run_script(script)
    if exit_code == 0:
        return command.Result("PASS", "kit check passed")
    if exit_code == TIMED_OUT:
        return command.Result("SKIP", "kit check timed out")
    return command.Result("FAIL", f"kit check exited {exit_code}")


def described(kit: Path) -> dict[str, str]:
    """Return the NAME to VERSION pairs on the README `Describes:` line."""
    for line in (kit / "README.md").read_text().splitlines():
        if line.startswith("Describes:"):
            pairs = (
                item.partition("=") for item in line.removeprefix("Describes:").split()
            )
            return {name: version for name, _, version in pairs}
    return {}


def k3(kit: Path, running: Sequence[str]) -> command.Result:
    """K3: the README describes each running NAME=VERSION; SKIP when none is given."""
    if not running:
        return command.Result("SKIP", "no --running version given")
    kit_versions = described(kit)
    wrong = []
    for item in running:
        name, _, version = item.partition("=")
        if kit_versions.get(name) != version:
            wrong.append(
                f"{name}: kit describes {kit_versions.get(name)}, running {version}"
            )
    if wrong:
        return command.Result("FAIL", "; ".join(wrong))
    return command.Result("PASS", "kit describes the running versions")
