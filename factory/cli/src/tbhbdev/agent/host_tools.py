"""Configure host paths and pinned tools for agent runs."""

import os
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

from tbhbdev.agent.model import OS, Invalid, Settings
from tbhbdev.pinned_tools import pins as tool_pins
from tbhbdev.support import host_tools
from tbhbdev.support import resolve as pinned_resolve


def search_path(settings: Settings, os: OS) -> tuple[str, ...]:
    entries = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    if os is OS.MACOS:
        entries.extend(("/opt/homebrew/bin", "/usr/local/bin"))
    return (*entries, *settings.sandbox.host_path)


def pinned_check_tools(
    workspace: Path, home: Path
) -> tuple[dict[str, str], dict[str, str]]:
    try:
        pins = tool_pins.read_pins(workspace)
        return pins, tool_pins.installed_tools(pins, home)
    except (OSError, TypeError, ValueError) as exc:
        message = "could not read the check tool pins from mise.toml"
        raise Invalid(message) from exc


def install_pins(workspace: Path, home: Path) -> None:
    """Install the checkout's mise pins, or refuse the run with mise's reason."""
    if reason := pinned_resolve.install_pins(workspace, home):
        message = f"could not install the mise pins in {workspace}: {reason}"
        raise Invalid(message)


def check_tool_path(executables: Mapping[str, str], path: str) -> str:
    return tool_pins.check_tool_path(executables, path)


def harness_path(
    account: str, shipped: tuple[str, ...], pinned: Mapping[str, str]
) -> str:
    inherited = ":".join((os.environ.get("PATH", os.defpath), account))
    return ":".join((*shipped, check_tool_path(pinned, inherited)))


def require_check_tools(workspace: Path, env: Mapping[str, str] | None) -> None:
    if env is None:
        return
    home = Path.home()
    pins, installed = pinned_check_tools(workspace, home)
    missing = {
        key: pin
        for key, pin in pins.items()
        if tool_pins.CHECK_TOOLS[key] not in installed
    }
    # Preserve the version in a refusal when the account has a different one.
    account = tool_pins.path_tools(missing, env["PATH"])
    probe_env = {**env, "PATH": check_tool_path(installed, env["PATH"])}
    problems = tool_pins.pin_problems(pins, account | installed, probe_env, home)
    # An account tool at the pinned version still leaves the exact install missing.
    for key, pin in missing.items():
        if key not in problems:
            problems[key] = (
                f"{tool_pins.CHECK_TOOLS[key]} missing, expected pinned version {pin}"
            )
    problems = {key: problems[key] for key in pins if key in problems}
    if problems:
        details = ", ".join(problems.values())
        message = (
            f"pinned check tools: {details}. Run `tbhbdev install` "
            "from a checkout at the run's starting ref."
        )
        raise Invalid(message)


@contextmanager
def configured(settings: Settings, os: OS) -> Generator[None]:
    token = host_tools.host_search.set(":".join(search_path(settings, os)))
    try:
        yield
    finally:
        host_tools.host_search.reset(token)


def account_tool(name: str) -> str:
    """Find a host tool on the host search path, then in the account's directories.

    Run-host's own PATH can be reduced, so a tool the account installed in
    /usr/local/bin or under the home directory is found here regardless.
    """
    home = Path.home()
    search = ":".join((host_tools.search(), *host_tools.account_path(str(home))))
    try:
        return host_tools.resolve(name, search)
    except Invalid:
        if installed := tool_pins.installed_tool(name, home):
            return str(Path(installed).resolve())
        raise
