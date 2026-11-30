"""Resolve host commands independently of the caller's search path."""

import base64
import os
import shutil
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

from tbhbdev.alpha.agent.model import Invalid, Os, Settings
from tbhbdev.pinned_tools import pins as tool_pins
from tbhbdev.pinned_tools import resolve as pinned_resolve

_SEARCH: ContextVar[str] = ContextVar(
    "host_search", default="/usr/bin:/bin:/usr/sbin:/sbin"
)


def search_path(settings: Settings, os: Os) -> tuple[str, ...]:
    entries = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    if os is Os.MACOS:
        entries.extend(("/opt/homebrew/bin", "/usr/local/bin"))
    return (*entries, *settings.sandbox.host_path)


def account_path(home: str) -> tuple[str, ...]:
    """Search the run account's tool directories without sandbox settings."""
    return (
        f"{home}/.local/bin",
        f"{home}/.local/gh-bin",
        f"{home}/.bun/bin",
        f"{home}/.npm-global/bin",
        "/usr/local/bin",
        "/opt/homebrew/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    )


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
            f"pinned check tools: {details}. Run `tbhbdev alpha install` "
            "from a checkout at the run's starting ref."
        )
        raise Invalid(message)


def search() -> str:
    return _SEARCH.get()


def git_token_env(token: str | None) -> dict[str, str]:
    """Pass an HTTP token to Git without exposing it in the argument list."""
    if token is None:
        return {}
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }


@contextmanager
def configured(settings: Settings, os: Os) -> Generator[None]:
    token = _SEARCH.set(":".join(search_path(settings, os)))
    try:
        yield
    finally:
        _SEARCH.reset(token)


def resolve(name: str, path: str | None = None, *, follow_symlinks: bool = True) -> str:
    directories = search() if path is None else path
    found = shutil.which(name, path=directories)
    if found is None:
        message = f"host executable {name} was not found on PATH {directories}"
        raise Invalid(message)
    aliases = (Path(found), *(Path(p) for p in executable_links(Path(found))))
    if any(
        parent.name == "shims" and parent.parent.name == "mise"
        for alias in aliases
        for parent in (alias, alias.parent)
    ):
        message = (
            f"host executable {name} is a mise shim; "
            "configure its fixed install directory"
        )
        raise Invalid(message)
    return str(Path(found).resolve() if follow_symlinks else Path(found).absolute())


def executable_links(path: Path) -> tuple[str, ...]:
    """Record directory and file links while walking an executable path."""
    return tuple(str(p) for p in executable_components(path) if p.is_symlink())


def executable_components(path: Path) -> Generator[Path]:
    """Walk every directory and link, including targets containing parent steps."""
    path.resolve(strict=True)
    pending = deque(path.parts)
    current = Path(pending.popleft())
    yield current
    while pending:
        part = pending.popleft()
        if part == "..":
            current = current.parent
            continue
        current /= part
        yield current
        if current.is_symlink():
            target = current.readlink()
            if target.is_absolute():
                current = Path(target.anchor)
                yield current
                pending.extendleft(reversed(target.parts[1:]))
            else:
                current = current.parent
                pending.extendleft(reversed(target.parts))
