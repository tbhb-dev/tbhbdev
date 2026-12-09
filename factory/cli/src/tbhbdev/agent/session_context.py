# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""`tbhbdev session-context`: tell the model which host it runs on.

A Claude Code SessionStart hook, which fires on startup, resume, clear and
compact. Claude Code adds its stdout to the model's context. It prints the
host name and its role, the other hosts, the operating system and the local
time. The hosts come from `[harness] hosts` in the user config, a list of
`"name=role"` strings (see tbhbdev.userconfig). Without that key, the hook
prints no host lines, and it always exits 0.

`[harness] standing_file` names a TOML file of standing crons and PR
subscriptions, which a restart drops. For each `[[cron]]` (`schedule`,
`prompt`) and `[[subscription]]` (`pr`, `event`) the hook prints a line that
tells the session to recreate it; it recreates nothing itself. A subscription
takes only the events in `EVENTS`; the hook skips any other and names it. A
missing file prints nothing.
"""

import getpass
import platform
import socket
import sys
import tomllib
from datetime import datetime
from pathlib import Path

from tbhbdev import userconfig

TABLE = "harness"
EVENTS = ("opened", "closed", "ready")
GITHUB_WRITES = (
    "Use `tbhbdev` for GitHub writes, never raw `gh`: "
    "`tbhbdev pr create|check [DRAFT]`, `pr ready N`, "
    "`pr close N --reason TEXT`, `merge N`, `review draft N`, "
    "`agent launch --host H --repo R --model M --effort E --profile build|review "
    "--reason TEXT NAME PROMPT_FILE`; `tbhbdev --help` lists the rest."
)


def os_name() -> str:
    """The operating system's name and version."""
    system = platform.system()
    if system == "Darwin":
        return f"macOS {platform.mac_ver()[0]}"
    if system == "Linux":
        try:
            return f"Linux {platform.freedesktop_os_release().get('PRETTY_NAME', '')}"
        except OSError:
            return "Linux"
    return f"{system} {platform.release()}"


def parse_hosts(entries: list[str]) -> dict[str, str]:
    """The `name=role` ENTRIES as a name-to-role dict; a bare name has no role."""
    hosts: dict[str, str] = {}
    for entry in entries:
        name, _, role = entry.partition("=")
        hosts[name.strip()] = role.strip()
    return hosts


def context(hosts: dict[str, str], host: str, now: datetime) -> str:
    """The context text for a session on HOST at NOW."""
    role = hosts.get(host)
    others = ", ".join(name for name in hosts if name != host)
    lines = [
        f"Session host: this session runs on {host}"
        + (f" ({role})" if role else "")
        + f", {os_name()}, as user {getpass.getuser()}."
    ]
    if others:
        lines.append(
            f"Other hosts: {others}. Reach them only over ssh; "
            f'"this machine" and "local" mean {host}.'
        )
    lines.append(f"Local time at session start: {now:%Y-%m-%d %H:%M %Z}.")
    lines.append(GITHUB_WRITES)
    return "\n".join(lines)


def standing_lines(text: str) -> list[str]:
    """One recreate line for each cron and subscription in the TOML TEXT.

    A subscription with an event outside `EVENTS` gets a line that names it and
    says it was skipped.

    Raises:
        ValueError: An entry lacks a field.
    """
    data = tomllib.loads(text)
    lines: list[str] = []
    for cron in data.get("cron", []):
        if "schedule" not in cron or "prompt" not in cron:
            message = "a [[cron]] entry needs schedule and prompt"
            raise ValueError(message)
        lines.append(
            f"Recreate the standing cron `{cron['schedule']}`: {cron['prompt']}"
        )
    for sub in data.get("subscription", []):
        if "pr" not in sub or "event" not in sub:
            message = "a [[subscription]] entry needs pr and event"
            raise ValueError(message)
        if sub["event"] in EVENTS:
            lines.append(
                f"Recreate the standing subscription to PR {sub['pr']} "
                f"{sub['event']} events."
            )
        else:
            lines.append(
                f"Skipped the standing subscription to PR {sub['pr']}: "
                f"event `{sub['event']}` is not one of {', '.join(EVENTS)}."
            )
    return lines


def main() -> int:
    """Print the session context; a missing config or any failure prints nothing."""
    try:
        lines: list[str] = []
        entries = userconfig.optional_strings(TABLE, "hosts")
        if entries:
            host = socket.gethostname().split(".")[0]
            lines.append(
                context(parse_hosts(entries), host, datetime.now().astimezone())
            )
        standing = userconfig.optional_string(TABLE, "standing_file")
        if standing and (file := Path(standing).expanduser()).is_file():
            lines.extend(standing_lines(file.read_text()))
        if lines:
            print("\n".join(lines))
    except Exception as exc:  # noqa: BLE001  # a broken hook must not stop a session
        print(f"session-context: {exc}", file=sys.stderr)
    return 0
