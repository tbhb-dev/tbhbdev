"""Probe capacity and choose where to launch."""

import sys
import time
from contextlib import suppress
from typing import TYPE_CHECKING

from tbhbdev import telemetry
from tbhbdev.agent import admission, transport
from tbhbdev.agent.decisions import limits, remote_host
from tbhbdev.agent.driver import version_heal
from tbhbdev.agent.launch.decisions.hosts import candidates, passed_over, select_host
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.support import ssh

if TYPE_CHECKING:
    import argparse

    from tbhbdev.agent.launch.decisions.launch import LaunchOptions
    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import OS, Host, Settings

type Probe = tuple[limits.AdmissionReading | None, limits.Decision]
type UsableEntry = tuple[float, Host, str, limits.AdmissionReading]


class RefusalError(Invalid):
    """A host-probe refusal carrying its structured reason and judged numbers."""

    def __init__(
        self,
        message: str,
        *,
        reason: limits.Reason,
        reading: limits.AdmissionReading | None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.reading = reading


class NoHostError(Invalid):
    """Automatic selection found no eligible host; the message names each one."""


def _require_enabled(host: Host) -> None:
    if host.max_concurrent_runs == 0:
        message = f"{host.name}: max_concurrent_runs is 0"
        raise Invalid(message)


def read_limits(
    settings: Settings,
    host: Host,
    profile: Profile,
    *,
    ignore: bool,
    timeout: float,
) -> Probe:
    """Heal if needed, then read and judge the host's limits in one SSH call."""
    _require_enabled(host)
    failed = version_heal.heal_candidate(settings, host, timeout)
    if failed is not None:
        mismatch, error = failed
        cause = f"heal failed: {error}"
        detail = f"{mismatch}; {cause}" if mismatch else cause
        return None, limits.Decision(
            refuse=True, message=f"{host.name}: {detail}", reason="heal"
        )
    return probe_limits(settings, host, profile, ignore=ignore, timeout=timeout)


def probe_limits(
    settings: Settings,
    host: Host,
    profile: Profile,
    *,
    ignore: bool,
    timeout: float,
) -> Probe:
    """Read and judge the host's limits in one SSH call, without healing it."""
    _require_enabled(host)
    unfit = False
    try:
        text, unfit = limits.split_unfit(
            transport.shell(settings, host, remote_host.limits(host), timeout=timeout)
        )
        found, held_slots, recent = limits.parse_probe(text)
    except ssh.TransportError as exc:
        found, held_slots, recent = str(exc), 0, 0
    memory_mib = (
        settings.review_memory_mib
        if profile is Profile.REVIEW
        else settings.run_memory_mib
    )
    decision = limits.judge(host, found, memory_mib, recent=recent, ignore=ignore)
    if unfit:
        decision = limits.warn_unfit(host, decision)
    reading = (
        limits.AdmissionReading(
            found.load,
            found.cpus,
            found.memory_available,
            found.pressure,
            recent,
            held_slots,
        )
        if isinstance(found, limits.Reading)
        else None
    )
    return reading, decision


def enforce(probe: Probe) -> limits.AdmissionReading | None:
    """Refuse or warn based on one judged reading, returning the parsed reading."""
    reading, decision = probe
    if decision.reason is not None:
        raise RefusalError(decision.message, reason=decision.reason, reading=reading)
    if decision.message:
        print(decision.message, file=sys.stderr)
    return reading


def check_limits(
    settings: Settings,
    host: Host,
    profile: Profile,
    *,
    ignore: bool,
    timeout: float = 30,
) -> limits.AdmissionReading | None:
    """Refuse or warn based on one host reading, returning the parsed reading."""
    return enforce(read_limits(settings, host, profile, ignore=ignore, timeout=timeout))


def slot_is_full(
    settings: Settings, host: Host, profile: Profile, timeout: float
) -> bool | None:
    """Ask the host whether a slot is taken; None when it could not answer."""
    if timeout <= 0:
        return None
    with suppress(ssh.TransportError, transport.CollisionError):
        slot = transport.shell(
            settings, host, remote_host.check_slot(host, profile), timeout=timeout
        )
        return slot.strip() == admission.SLOT_FULL
    return None


def _heal_cause(
    settings: Settings, host: Host, now: float, probe_deadline: float, *, heal: bool
) -> str | None:
    """The failed heal that drops HOST, or None when it healed or needs none."""
    if not heal:
        return None
    failed = version_heal.heal_candidate(
        settings, host, probe_deadline - now, probe_deadline
    )
    return None if failed is None else f"{host.name}: {failed[1]}"


def _read(
    settings: Settings, host: Host, profile: Profile, timeout: float, *, heal: bool
) -> Probe:
    read = read_limits if heal else probe_limits
    return read(settings, host, profile, ignore=False, timeout=timeout)


def usable_hosts(
    settings: Settings,
    system: OS,
    args: LaunchOptions | argparse.Namespace,
    deadline: float,
    *,
    exclude: str | None = None,
) -> tuple[list[UsableEntry], list[str], Probe | None]:
    """Heal and rank the eligible hosts of SYSTEM; see `rank_hosts`."""
    eligible = candidates(settings, system, args.account, exclude)
    return rank_hosts(settings, eligible, args, deadline, heal=True)


def rank_hosts(
    settings: Settings,
    eligible: list[Host],
    args: LaunchOptions | argparse.Namespace,
    deadline: float,
    *,
    heal: bool,
) -> tuple[list[UsableEntry], list[str], Probe | None]:
    """Return eligible hosts, confirmed free slots first, each by load per core.

    The second item lists the refusals that dropped a host, one line each.
    The third item is the last failed heal or limits probe, if any.
    `heal=False` judges each host as it is, leaving its version alone.

    A host whose slot check timed out, failed, or had no time left ranks after
    every host whose slot check answered not full.
    """
    confirmed: list[UsableEntry] = []
    unconfirmed: list[UsableEntry] = []
    causes: list[str] = []
    refusal: Probe | None = None
    profile = Profile(args.profile)
    account = args.account
    for index, candidate in enumerate(eligible):
        host = select_host(settings, candidate.name, account)
        now = time.monotonic()
        if now >= deadline:
            break
        probe_deadline = now + min(30, (deadline - now) / (len(eligible) - index))
        cause = _heal_cause(settings, host, now, probe_deadline, heal=heal)
        if cause is not None:
            causes.append(cause)
            refusal = (
                None,
                limits.Decision(refuse=True, message=cause, reason="heal"),
            )
            continue
        if (timeout := probe_deadline - time.monotonic()) <= 0:
            continue
        reading, decision = _read(settings, host, profile, timeout, heal=heal)
        if decision.refuse or reading is None:
            causes.append(decision.message)
            refusal = (reading, decision)
            continue
        # An older host may lack the probe until version synchronization.
        # The launch still checks capacity when it claims a slot.
        entry = (reading.load / reading.cpus, host, decision.message, reading)
        full = slot_is_full(settings, host, profile, probe_deadline - time.monotonic())
        if full:
            causes.append(f"{host.name}: no free slot")
            continue
        group = unconfirmed if full is None else confirmed
        group.append(entry)
    ranked = [
        *sorted(confirmed, key=lambda entry: entry[0]),
        *sorted(unconfirmed, key=lambda entry: entry[0]),
    ]
    return ranked, causes, refusal


def _no_host(
    settings: Settings,
    args: LaunchOptions | argparse.Namespace,
    causes: list[str],
    refusal: Probe | None,
) -> NoHostError:
    """The refusal naming every host automatic selection passed over or lost."""
    message = "; ".join(
        [
            f"no usable {args.os} hosts for automatic selection",
            "check auto_select and host limits",
            *passed_over(settings, args.os, args.account),
            *causes,
        ]
    )
    if refusal is not None and refusal[1].reason is not None:
        telemetry.attributes(
            **{"tbhb.agent.reason": refusal[1].reason},
            **reading_attributes(refusal[0]),
        )
    return NoHostError(message)


def select_launch_host(
    settings: Settings,
    args: LaunchOptions | argparse.Namespace,
    deadline: float,
    *,
    heal: bool = True,
) -> tuple[Host, limits.AdmissionReading]:
    if args.ignore_limits:
        message = "--ignore-limits requires --host"
        raise Invalid(message)
    # Reserve half the launch wait for preflight and startup on the selected host.
    usable, causes, refusal = rank_hosts(
        settings,
        candidates(settings, args.os, args.account, None),
        args,
        deadline - settings.launch_wait_seconds / 2,
        heal=heal,
    )
    if not usable:
        raise _no_host(settings, args, causes, refusal)
    _, host, message, reading = usable[0]
    if message:
        print(message, file=sys.stderr)
    return host, reading


def check_slot(settings: Settings, run: Run, deadline: float) -> None:
    """Refuse a named host whose slot check answers full, unless limits are ignored."""
    if not run.ignore_limits and slot_is_full(
        settings,
        run.host,
        run.request.profile,
        min(30, deadline - time.monotonic()),
    ):
        message = f"{run.host.name}: no free slot"
        raise admission.SlotFullError(message)


def check_named_host(
    settings: Settings,
    args: LaunchOptions | argparse.Namespace,
    run: Run,
    deadline: float,
    *,
    heal: bool = True,
) -> limits.AdmissionReading | None:
    try:
        read = read_limits if heal else probe_limits
        reading = enforce(
            read(
                settings,
                run.host,
                run.request.profile,
                ignore=run.ignore_limits,
                timeout=deadline - time.monotonic(),
            )
        )
        check_slot(settings, run, deadline)
    except Invalid as exc:
        if not heal:
            # Listing alternatives heals them; the caller picks the next host.
            raise
        usable, _, _ = usable_hosts(
            settings, run.host.os, args, deadline, exclude=run.host.name
        )
        names = ", ".join(host.name for _, host, _, _ in usable)
        message = f"{exc}; available alternatives: {names or 'none'}"
        if isinstance(exc, RefusalError):
            raise RefusalError(message, reason=exc.reason, reading=exc.reading) from exc
        raise Invalid(message) from exc
    else:
        return reading


def reading_attributes(
    reading: limits.AdmissionReading | None,
) -> dict[str, telemetry.AttributeValue]:
    """Return the `tbhb.agent.host.*` span attributes for one host reading."""
    if reading is None:
        return {}
    return {
        f"tbhb.agent.host.{k}": v for k, v in reading.to_dict().items() if v is not None
    }


def launch_host(
    settings: Settings,
    args: LaunchOptions | argparse.Namespace,
    run: Run | None,
    deadline: float,
    *,
    heal: bool = True,
) -> tuple[Host, limits.AdmissionReading | None]:
    """Judge the launch host; `heal=False` leaves a named host's version alone."""
    try:
        if run is None:
            return select_launch_host(settings, args, deadline, heal=heal)
        reading = check_named_host(settings, args, run, deadline, heal=heal)
    except RefusalError as exc:
        telemetry.attributes(
            **{"tbhb.agent.outcome": "refused", "tbhb.agent.reason": exc.reason},
            **reading_attributes(exc.reading),
        )
        raise
    except Invalid:
        telemetry.attributes(**{"tbhb.agent.outcome": "refused"})
        raise
    return run.host, reading


def admit_launch_host(
    settings: Settings,
    args: LaunchOptions | argparse.Namespace,
    run: Run,
    deadline: float,
) -> tuple[Host, limits.AdmissionReading | None]:
    """Admit the launch host without healing; an automatic pick may be replaced.

    A refused automatic pick is dropped for the rest of the launch and the
    remaining eligible hosts are ranked within the same DEADLINE. A named host
    keeps its refusal.
    """
    if args.host is not None:
        return launch_host(settings, args, run, deadline, heal=False)
    try:
        return run.host, check_named_host(settings, args, run, deadline, heal=False)
    except Invalid as exc:
        first = exc
    others = candidates(settings, args.os, args.account, run.host.name)
    usable, causes, refusal = rank_hosts(settings, others, args, deadline, heal=False)
    if not usable:
        if refusal is None and isinstance(first, RefusalError):
            decision = limits.Decision(
                refuse=True, message=str(first), reason=first.reason
            )
            refusal = (first.reading, decision)
        raise _no_host(settings, args, [str(first), *causes], refusal)
    _, host, message, reading = usable[0]
    if message:
        print(message, file=sys.stderr)
    return host, reading
