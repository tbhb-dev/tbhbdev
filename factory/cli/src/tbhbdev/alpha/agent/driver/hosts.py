"""Probe capacity and choose where to launch."""

from __future__ import annotations

import sys
import time
from contextlib import suppress
from typing import TYPE_CHECKING

from tbhbdev import telemetry
from tbhbdev.alpha.agent import admission, transport
from tbhbdev.alpha.agent.decisions import limits, remote_host
from tbhbdev.alpha.agent.driver import version_heal
from tbhbdev.alpha.agent.driver.decisions.hosts import candidates, select_host
from tbhbdev.alpha.agent.model import Invalid, Profile

if TYPE_CHECKING:
    import argparse

    from tbhbdev.alpha.agent.driver.decisions.metadata import Run
    from tbhbdev.alpha.agent.model import Host, Os, Settings


def read_limits(
    settings: Settings,
    host: Host,
    profile: Profile,
    *,
    ignore: bool,
    timeout: float,
) -> tuple[limits.Reading | str, bool, str]:
    """Heal if needed, then read and judge the host's limits in one SSH call."""
    if host.max_concurrent_runs == 0:
        message = f"{host.name}: max_concurrent_runs is 0"
        raise Invalid(message)
    failed = version_heal.heal_candidate(settings, host, timeout)
    if failed is not None:
        mismatch, error = failed
        cause = f"heal failed: {error}"
        detail = f"{mismatch}; {cause}" if mismatch else cause
        return cause, True, f"{host.name}: {detail}"
    try:
        found, _, recent = limits.parse_probe(
            transport.shell(settings, host, remote_host.limits(host), timeout=timeout)
        )
    except transport.TransportError as exc:
        found, recent = str(exc), 0
    memory_mib = (
        settings.review_memory_mib
        if profile is Profile.REVIEW
        else settings.run_memory_mib
    )
    refuse, message = limits.decide(
        host, found, memory_mib, recent=recent, ignore=ignore
    )
    return found, refuse, message


def check_limits(
    settings: Settings,
    host: Host,
    profile: Profile,
    *,
    ignore: bool,
    timeout: float = 30,
) -> None:
    """Refuse or warn based on one host reading."""
    _, refuse, message = read_limits(
        settings, host, profile, ignore=ignore, timeout=timeout
    )
    if refuse:
        raise Invalid(message)
    if message:
        print(message, file=sys.stderr)


def usable_hosts(
    settings: Settings,
    system: Os,
    args: argparse.Namespace,
    deadline: float,
    *,
    exclude: str | None = None,
) -> tuple[list[tuple[float, Host, str]], list[str]]:
    """Return eligible hosts, confirmed free slots first, each by 1-minute load.

    The second item lists the failed heals that dropped a host, one line each.

    A host whose slot check timed out, failed, or had no time left ranks after
    every host whose slot check answered not full.
    """
    confirmed: list[tuple[float, Host, str]] = []
    unconfirmed: list[tuple[float, Host, str]] = []
    causes: list[str] = []
    profile = Profile(args.profile)
    account = args.account
    eligible = candidates(settings, system, account, exclude)
    for index, candidate in enumerate(eligible):
        host = select_host(settings, candidate.name, account)
        now = time.monotonic()
        if now >= deadline:
            break
        probe_deadline = now + min(30, (deadline - now) / (len(eligible) - index))
        failed = version_heal.heal_candidate(
            settings, host, probe_deadline - now, probe_deadline
        )
        if failed is not None:
            causes.append(f"{host.name}: {failed[1]}")
            continue
        if (timeout := probe_deadline - time.monotonic()) <= 0:
            continue
        found, refuse, message = read_limits(
            settings,
            host,
            profile,
            ignore=False,
            timeout=timeout,
        )
        if refuse or not isinstance(found, limits.Reading):
            continue
        # An older host may lack the probe until version synchronization.
        # The launch still checks capacity when it claims a slot.
        entry = (found.load, host, message)
        group = unconfirmed
        slot_timeout = probe_deadline - time.monotonic()
        if slot_timeout > 0:
            with suppress(transport.TransportError, transport.CollisionError):
                slot = transport.shell(
                    settings,
                    host,
                    remote_host.check_slot(host, profile),
                    timeout=slot_timeout,
                )
                if slot.strip() == admission.SLOT_FULL:
                    continue
                group = confirmed
        group.append(entry)
    ranked = [
        *sorted(confirmed, key=lambda entry: entry[0]),
        *sorted(unconfirmed, key=lambda entry: entry[0]),
    ]
    return ranked, causes


def select_exec_host(
    settings: Settings, args: argparse.Namespace, deadline: float
) -> Host:
    if args.ignore_limits:
        message = "--ignore-limits requires --host"
        raise Invalid(message)
    # Reserve half the launch wait for preflight and startup on the selected host.
    usable, causes = usable_hosts(
        settings, args.os, args, deadline - settings.launch_wait_seconds / 2
    )
    if not usable:
        message = "; ".join(
            [
                f"no usable {args.os} hosts for automatic selection",
                "check auto_select and host limits",
                *causes,
            ]
        )
        raise Invalid(message)
    _, host, message = usable[0]
    if message:
        print(message, file=sys.stderr)
    return host


def check_named_host(
    settings: Settings, args: argparse.Namespace, run: Run, deadline: float
) -> None:
    try:
        check_limits(
            settings,
            run.host,
            run.request.profile,
            ignore=run.ignore_limits,
            timeout=deadline - time.monotonic(),
        )
    except Invalid as exc:
        usable, _ = usable_hosts(
            settings, run.host.os, args, deadline, exclude=run.host.name
        )
        names = ", ".join(host.name for _, host, _ in usable)
        message = f"{exc}; available alternatives: {names or 'none'}"
        raise Invalid(message) from exc


def launch_host(
    settings: Settings, args: argparse.Namespace, run: Run | None, deadline: float
) -> Host:
    try:
        if run is None:
            return select_exec_host(settings, args, deadline)
        check_named_host(settings, args, run, deadline)
    except Invalid:
        telemetry.attributes(**{"tbhb.agent.outcome": "refused"})
        raise
    return run.host
