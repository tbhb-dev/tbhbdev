"""Host-class checks for the agent run sweep schedule.

Each function returns what is wrong, one line per gap, and an empty list when
nothing is, matching `tbhbops.dsm_accounts` and `tbhbops.tailnet_policy`.
"""

import configparser
import plistlib
import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

SWEEP_ARGS = ("alpha", "agent", "sweep")
MACOS_LABEL = "dev.tbhb.agent.sweep"
_SYSTEMD_DURATION = re.compile(r"^(?P<value>[0-9]+)(?:s|sec|m|min|h|hr)$")


def _runs_sweep(argv: list[str]) -> bool:
    return (
        len(argv) >= 4
        and Path(argv[0]).name == "tbhbdev"
        and tuple(argv[1:4]) == SWEEP_ARGS
    )


def _valid_systemd_interval(raw: str) -> bool:
    match = _SYSTEMD_DURATION.fullmatch(raw.strip())
    return match is not None and int(match["value"]) > 0


def _linux_gaps(
    host: str,
    service_text: str | None,
    timer_text: str | None,
    *,
    enabled: bool,
    active: bool,
) -> list[str]:
    gaps: list[str] = []
    if service_text is None:
        gaps.append(f"{host}: sweep service unit is missing")
    else:
        service = configparser.ConfigParser(interpolation=None)
        try:
            service.read_string(service_text)
            exec_start = service.get("Service", "ExecStart", fallback="")
            argv = shlex.split(exec_start)
        except configparser.Error, ValueError:
            gaps.append(f"{host}: sweep service unit is invalid")
        else:
            if not _runs_sweep(argv):
                gaps.append(
                    f"{host}: sweep service does not run tbhbdev alpha agent sweep"
                )

    if timer_text is None:
        gaps.append(f"{host}: sweep timer unit is missing")
    else:
        timer = configparser.ConfigParser(interpolation=None)
        try:
            timer.read_string(timer_text)
        except configparser.Error:
            gaps.append(f"{host}: sweep timer unit is invalid")
        else:
            interval = timer.get("Timer", "OnUnitActiveSec", fallback="")
            if not _valid_systemd_interval(interval):
                gaps.append(f"{host}: sweep timer has no valid interval")

    if not enabled:
        gaps.append(f"{host}: sweep timer is not enabled")
    if not active:
        gaps.append(f"{host}: sweep timer is not active")
    return gaps


def _macos_gaps(host: str, plist_text: str | None, *, loaded: bool) -> list[str]:
    gaps: list[str] = []
    if plist_text is None:
        gaps.append(f"{host}: sweep launch daemon plist is missing")
    else:
        try:
            data = plistlib.loads(plist_text.encode("utf-8"))
        except plistlib.InvalidFileException, ValueError, TypeError:
            gaps.append(f"{host}: sweep launch daemon plist is invalid")
        else:
            if not isinstance(data, dict):
                gaps.append(f"{host}: sweep launch daemon plist is invalid")
            else:
                if data.get("Label") != MACOS_LABEL:
                    gaps.append(
                        f"{host}: sweep launch daemon label is not {MACOS_LABEL}"
                    )
                if data.get("UserName") != "agent":
                    gaps.append(f"{host}: sweep launch daemon does not run as agent")
                raw_args = data.get("ProgramArguments")
                if (
                    not isinstance(raw_args, list)
                    or not all(isinstance(item, str) for item in raw_args)
                    or not _runs_sweep(raw_args)
                ):
                    gaps.append(
                        f"{host}: sweep launch daemon does not run tbhbdev alpha agent sweep"
                    )
                interval = data.get("StartInterval")
                if (
                    not isinstance(interval, int)
                    or isinstance(interval, bool)
                    or interval <= 0
                ):
                    gaps.append(
                        f"{host}: sweep launch daemon has no valid StartInterval"
                    )

    if not loaded:
        gaps.append(f"{host}: sweep launch daemon is not loaded")
    return gaps


def schedule_gaps(
    host: str,
    system: str,
    *,
    service_text: str | None = None,
    timer_text: str | None = None,
    enabled: bool = False,
    active: bool = False,
    plist_text: str | None = None,
    loaded: bool = False,
) -> list[str]:
    """Return missing or invalid sweep schedule findings for one agent host."""
    if system == "Linux":
        return _linux_gaps(
            host, service_text, timer_text, enabled=enabled, active=active
        )
    if system == "Darwin":
        return _macos_gaps(host, plist_text, loaded=loaded)
    return [f"{host}: unsupported agent host system {system!r}"]


def playbook_coverage_gaps(
    hosts: Mapping[str, str],
    covered_hosts: Iterable[str],
    role_systems: Iterable[str],
) -> list[str]:
    """Return Unix agent hosts lacking an `agent_account` play or OS schedule."""
    covered = set(covered_hosts)
    systems = set(role_systems)
    gaps: list[str] = []
    for host in sorted(hosts):
        if host not in covered:
            gaps.append(f"{host}: no playbook applies agent_account")
        if hosts[host] not in systems:
            gaps.append(
                f"{host}: agent_account has no sweep schedule for {hosts[host]}"
            )
    return gaps
