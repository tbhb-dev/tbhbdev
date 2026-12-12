"""Resolve configured hosts and accounts for the coordinator."""

from dataclasses import replace
from typing import TYPE_CHECKING

from tbhbdev.agent.model import OS, Host, Invalid

if TYPE_CHECKING:
    from tbhbdev.agent.model import Settings


def select_host(settings: Settings, name: str | None, account: str | None) -> Host:
    for host in settings.hosts:
        if host.name == name:
            chosen = host.account if account is None else account
            if chosen not in host.accounts:
                message = f"account {chosen!r} isn't one of the accounts of {name}"
                raise Invalid(message)
            return replace(host, account=chosen)
    message = f"host {name!r} isn't configured"
    raise Invalid(message)


def recorded_host(settings: Settings, name: str, account: str) -> Host:
    """The host a run record names, or a stand-in once its config block is gone.

    The stand-in carries only what the record holds, so the run stays manageable.
    It is never a launch target: launches go through `select_host`.
    """
    if any(host.name == name for host in settings.hosts):
        return select_host(settings, name, account)
    return Host(name, OS.LINUX, "sh", account, (account,), max_concurrent_runs=0)


def candidates(
    settings: Settings, system: OS, account: str | None, exclude: str | None
) -> list[Host]:
    return [
        host
        for host in settings.hosts
        if host.auto_select
        and host.os is system
        and host.name != exclude
        and host.max_concurrent_runs != 0
        and (account is None or account in host.accounts)
    ]


def passed_over(settings: Settings, system: OS, account: str | None) -> list[str]:
    """One line per host of SYSTEM that automatic selection never tries."""
    lines = []
    for host in settings.hosts:
        if host.os is not system:
            continue
        if not host.auto_select:
            why = "auto_select is off"
        elif host.max_concurrent_runs == 0:
            why = "max_concurrent_runs is 0"
        elif account is not None and account not in host.accounts:
            why = f"account {account!r} isn't one of its accounts"
        else:
            continue
        lines.append(f"{host.name}: {why}")
    return lines
