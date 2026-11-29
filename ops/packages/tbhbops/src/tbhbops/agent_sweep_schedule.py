"""Host-class checks for the agent run sweep schedule.

Each function returns one gap line per finding and an empty list when clean,
matching `tbhbops.dsm_accounts` and `tbhbops.tailnet_policy`.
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
_DURATION = re.compile(r"^(?P<value>[0-9]+)(?:s|sec|m|min|h|hr)$")


def _runs_sweep(argv: list[str]) -> bool:
    return (
        len(argv) >= 4
        and Path(argv[0]).name == "tbhbdev"
        and tuple(argv[1:4]) == SWEEP_ARGS
    )


def _ini(text: str) -> configparser.ConfigParser | None:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
    except configparser.Error:
        return None
    return parser


def _linux_gaps(
    host: str,
    svc_text: str | None,
    tmr_text: str | None,
    *,
    enabled: bool,
    active: bool,
) -> list[str]:
    gaps: list[str] = []
    if svc_text is None:
        gaps.append(f"{host}: sweep service unit is missing")
    elif (svc := _ini(svc_text)) is None:
        gaps.append(f"{host}: sweep service unit is invalid")
    else:
        try:
            argv = shlex.split(svc.get("Service", "ExecStart", fallback=""))
        except ValueError:
            gaps.append(f"{host}: sweep service unit is invalid")
        else:
            if not _runs_sweep(argv):
                gaps.append(f"{host}: sweep service lacks tbhbdev alpha agent sweep")
    if tmr_text is None:
        gaps.append(f"{host}: sweep timer unit is missing")
    elif (tmr := _ini(tmr_text)) is None:
        gaps.append(f"{host}: sweep timer unit is invalid")
    else:
        raw = tmr.get("Timer", "OnUnitActiveSec", fallback="").strip()
        if not ((m := _DURATION.fullmatch(raw)) and int(m["value"]) > 0):
            gaps.append(f"{host}: sweep timer has no valid interval")
    gaps += [f"{host}: sweep timer is not enabled"] if not enabled else []
    gaps += [f"{host}: sweep timer is not active"] if not active else []
    return gaps


def _macos_gaps(host: str, plist_text: str | None, *, loaded: bool) -> list[str]:
    gaps: list[str] = []
    if plist_text is None:
        gaps.append(f"{host}: sweep launch daemon plist is missing")
    else:
        try:
            data = plistlib.loads(plist_text.encode("utf-8"))
        except plistlib.InvalidFileException, ValueError, TypeError:
            data = None
        if not isinstance(data, dict):
            gaps.append(f"{host}: sweep launch daemon plist is invalid")
        else:
            if data.get("Label") != MACOS_LABEL:
                gaps.append(f"{host}: sweep daemon label is not {MACOS_LABEL}")
            if data.get("UserName") != "agent":
                gaps.append(f"{host}: sweep daemon does not run as agent")
            args = data.get("ProgramArguments")
            ok_args = (
                isinstance(args, list)
                and all(isinstance(x, str) for x in args)
                and _runs_sweep(args)
            )
            if not ok_args:
                gaps.append(f"{host}: sweep daemon lacks tbhbdev alpha agent sweep")
            iv = data.get("StartInterval")
            if not isinstance(iv, int) or isinstance(iv, bool) or iv <= 0:
                gaps.append(f"{host}: sweep daemon has no valid StartInterval")
    gaps += [f"{host}: sweep launch daemon is not loaded"] if not loaded else []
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
    hosts: Mapping[str, str], covered: Iterable[str], systems: Iterable[str]
) -> list[str]:
    """Return Unix agent hosts lacking an `agent_account` play or OS schedule."""
    cov, sys_set = set(covered), set(systems)
    gaps: list[str] = []
    for host in sorted(hosts):
        gaps += (
            [f"{host}: no playbook applies agent_account"] if host not in cov else []
        )
        gaps += (
            [f"{host}: no sweep schedule for {hosts[host]}"]
            if hosts[host] not in sys_set
            else []
        )
    return gaps
