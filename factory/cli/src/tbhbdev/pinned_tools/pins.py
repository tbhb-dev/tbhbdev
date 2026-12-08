"""Check the versions of tools used by commits and pull requests."""

import errno
import json
import os
import re
import shutil
import subprocess  # nosec B404
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.support import process
from tbhbdev.support.base_dirs import load_base_dirs
from tbhbdev.support.resolve import installed_executable

if TYPE_CHECKING:
    from collections.abc import Mapping

VERSIONS = Path(__file__).with_name("pr-tool-versions.json")
PINNED = frozenset({"cspell", "gitleaks", "rumdl", "scc", "vale"})
CHECK_TOOLS = {
    "node": "node",
    "cspell": "cspell",
    "rumdl": "rumdl",
    "aqua:boyter/scc": "scc",
    "vale": "vale",
    "gitleaks": "gitleaks",
    "cocogitto": "cog",
    "ruff": "ruff",
    "shfmt": "shfmt",
    "shellcheck": "shellcheck",
    "buildifier": "buildifier",
    "tombi": "tombi",
    "github:owenlamont/ryl": "ryl",
    "actionlint": "actionlint",
    "editorconfig-checker": "editorconfig-checker",
}


def _parse_version(name: str, output: str) -> str | None:
    match = re.search(
        rf"^(?:{re.escape(name)} )?(?:version:? )?v?(\d[\w.+-]*)"
        r"(?: \([^\n]*\))?[ \t]*$",
        output.strip(),
        re.MULTILINE,
    )
    return match[1] if match else None


def version_problem(name: str, expected: str, output: str) -> str | None:
    """Explain why a bare or tool-prefixed version report fails the pin."""
    version = _parse_version(name, output)
    if version == expected:
        return None
    return f"reports {version or 'no version'}, expected pinned version {expected}"


def read_pins(top: Path) -> dict[str, str]:
    """Read the check-tool entries in the repository's mise configuration."""
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(top / "mise.toml", flags), "rb") as config:
            tools = tomllib.load(config).get("tools", {})
    except FileNotFoundError:
        return {}
    if not isinstance(tools, dict):
        message = "mise.toml [tools] must be a table"
        raise TypeError(message)
    table = cast("dict[str, object]", tools)
    pins: dict[str, str] = {}
    for key in CHECK_TOOLS:
        if key not in table:
            continue
        value = table[key]
        if not isinstance(value, str) or not re.fullmatch(r"\d[\w.+-]*", value):
            message = f"mise.toml must specify an exact version for {key}"
            raise ValueError(message)
        pins[key] = value
    return pins


def pin_problems(
    pins: Mapping[str, str],
    executables: Mapping[str, str],
    env: Mapping[str, str],
    cwd: Path,
) -> dict[str, str]:
    """Probe the executables and compare their versions with the pins."""
    problems: dict[str, str] = {}
    for key, expected in pins.items():
        name = CHECK_TOOLS[key]
        if name not in executables:
            problems[key] = f"{name} missing, expected pinned version {expected}"
            continue
        try:
            output = reported_version(executables[name], env=env, cwd=cwd)
        except OSError, UnicodeError:
            output = ""
        if problem := version_problem(name, expected, output):
            problems[key] = f"{name} {problem}"
    return problems


def installed_tools(pins: Mapping[str, str], home: Path) -> dict[str, str]:
    """Find executables in the exact mise install directories for these pins."""
    data = load_base_dirs(home=home).data_home
    root = Path(os.environ.get("MISE_DATA_DIR") or data / "mise")
    tools: dict[str, str] = {}
    for key, pin in pins.items():
        name = CHECK_TOOLS[key]
        if executable := installed_executable(root, key, pin, name):
            tools[name] = executable
    return tools


def path_tools(pins: Mapping[str, str], path: str) -> dict[str, str]:
    return {
        name: executable
        for key in pins
        if (executable := shutil.which(name := CHECK_TOOLS[key], path=path))
    }


def check_tool_path(executables: Mapping[str, str], path: str) -> str:
    """Prepend the unique parent directories of executables to path."""
    directories = dict.fromkeys(str(Path(tool).parent) for tool in executables.values())
    return os.pathsep.join(filter(None, (*directories, path)))


def installed_check_tools(
    top: Path, env: Mapping[str, str], home: Path
) -> tuple[dict[str, str], dict[str, str]]:
    """Return the check-tool pins and any differences in their exact installs."""
    pins = read_pins(top)
    installed = installed_tools(pins, home)
    probe_env = {**env, "PATH": check_tool_path(installed, env.get("PATH", ""))}
    return pins, pin_problems(pins, installed, probe_env, home)


def tool_command(
    args: list[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    timeout: int = 10,
) -> subprocess.CompletedProcess[str]:
    done = process.run(
        args,
        timeout=timeout,
        cwd=cwd,
        options=None if env is None else process.Options(env=env),
    )
    if done.outcome is process.Outcome.TIMED_OUT:
        message = f"{args[0]} did not finish within {timeout} seconds"
        raise TimeoutError(message)
    if done.outcome is process.Outcome.MISSING:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), args[0])
    return subprocess.CompletedProcess(
        args,
        cast("int", done.returncode),
        done.stdout.decode(),
        done.stderr.decode(errors="replace"),
    )


def reported_version(
    path: str, *, env: Mapping[str, str] | None = None, cwd: Path | None = None
) -> str:
    done = tool_command([path, "--version"], env=env, cwd=cwd)
    return done.stdout if done.returncode == 0 else ""


def pinned_version(name: str) -> str:
    try:
        versions = cast(
            "dict[str, object]", json.loads(VERSIONS.read_text(encoding="utf-8"))
        )
        version = versions[name]
    except (KeyError, OSError, TypeError, ValueError) as exc:
        message = f"cannot read the {name} version pin from {VERSIONS}"
        raise SystemExit(message) from exc
    if not isinstance(version, str) or not version:
        message = f"invalid {name} version pin in {VERSIONS}"
        raise SystemExit(message)
    return version
