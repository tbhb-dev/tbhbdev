"""Parsing the `[agent.host.afakt]` table of a host whose runs go to afakt."""

import re
from typing import TYPE_CHECKING

from tbhbdev.config.table import Table
from tbhbdev.support.model import Afakt, Invalid

if TYPE_CHECKING:
    from tbhbdev.config.model import Settings

_CODEX = "codex"
_IMAGE = re.compile(r"sha256:[0-9a-f]{64}")


def parse(host: Table) -> Afakt | None:
    """The afakt table of HOST, a `[[agent.host]]` entry, or None without one."""
    if "afakt" not in host.values:
        return None
    if host.flag("auto_select", default=False):
        host.fail("auto_select", "must not be true for a host with an afakt table")
    table = Table("[agent.host.afakt]", host.table("afakt").values)
    table.only("socket", "worker", "image", "llm_profiles")
    socket = table.path("socket")
    if not socket.startswith("/"):
        table.fail("socket", "must be an absolute path")
    image = table.text("image")
    if not _IMAGE.fullmatch(image):
        table.fail("image", f"must match {_IMAGE.pattern}")
    profiles = table.table("llm_profiles")
    profiles.value(_CODEX)
    if len(profiles.values) == 1:
        table.fail("llm_profiles", "must name at least one Claude source")
    return Afakt(
        socket=socket,
        worker=table.text("worker"),
        image=image,
        llm_profiles=tuple((name, profiles.text(name)) for name in profiles.values),
    )


def check(settings: Settings) -> None:
    """Refuse a second afakt table, and a Claude source that isn't configured."""
    found = [host.afakt for host in settings.hosts if host.afakt is not None]
    if len(found) > 1:
        message = "[[agent.host]] afakt is allowed for one host only"
        raise Invalid(message)
    known = {_CODEX, *(profile.name for profile in settings.claude.profiles)}
    for name in (name for afakt in found for name, _ in afakt.llm_profiles):
        if name not in known:
            message = (
                f"[agent.host.afakt.llm_profiles] {name} "
                "names no profile in [agent.claude.profiles]"
            )
            raise Invalid(message)
