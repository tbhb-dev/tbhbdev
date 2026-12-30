"""Locate and install tools pinned in a checkout's mise configuration."""

import os
import re
import shutil
import subprocess  # nosec B404
import tomllib
from pathlib import Path
from typing import cast

# These mise keys differ from the names of their executables.
_KEYS = {"cog": "cocogitto", "ryl": "github:owenlamont/ryl", "scc": "aqua:boyter/scc"}
# mise ends a failure with these lines, after the ones that say what failed.
_FOOTER = re.compile(r"mise ERROR (Version: |Run with --verbose)")
# mise's line for each tool it couldn't install, with mise's reason.
_FAILED = re.compile(r"mise \N{BALLOT X} (\S+) .*?\N{MIDDLE DOT} failed: (.+)")


def _executable(path: Path) -> str | None:
    return str(path) if path.is_file() and os.access(path, os.X_OK) else None


def installed_executable(root: Path, key: str, pin: str, name: str) -> str | None:
    """Find an executable in the install directory for an exact mise pin."""
    directory = root / "installs" / key.replace(":", "-").replace("/", "-") / pin
    # Mise uses bin directories, backend bin links, and extracted archives.
    candidates = (
        directory / name,
        directory / "bin" / name,
        directory / ".mise-bins" / name,
        directory / "node_modules/.bin" / name,
        *sorted(directory.glob(f"*/{name}")),
    )
    for candidate in candidates:
        if executable := _executable(candidate):
            return executable
    return None


def _newest_install(root: Path, key: str, name: str) -> str | None:
    """Find NAME in the highest-numbered mise install of KEY.

    A checkout that doesn't pin the tool, such as an afakt checkout on macOS
    where no mise install directory is on PATH, uses it. Links and names that
    aren't versions, such as "latest", are skipped.
    """
    installs = root / "installs" / key.replace(":", "-").replace("/", "-")
    if not installs.is_dir():
        return None
    versions = {
        tuple(map(int, entry.name.split("."))): entry.name
        for entry in installs.iterdir()
        if re.fullmatch(r"\d+(\.\d+)*", entry.name) and not entry.is_symlink()
    }
    for _, version in sorted(versions.items(), reverse=True):
        if executable := installed_executable(root, key, version, name):
            return executable
    return None


def _run_mise(args: list[str], top: Path, timeout: int) -> tuple[str, str]:
    try:
        result = subprocess.run(  # nosec B603
            args, cwd=top, capture_output=True, text=True, check=False, timeout=timeout
        )
    except OSError:
        return "", "mise not found"
    except subprocess.TimeoutExpired:
        return "", f"mise {args[1]} exited 124: timed out after {timeout} seconds"
    if not result.returncode:
        return result.stdout.strip(), ""

    lines = result.stderr.strip().splitlines()
    rest = [line for line in lines if line.strip() and not _FOOTER.match(line)]
    detail = rest[-1] if rest else "no stderr"
    failed = [f"{m[1]} failed: {m[2]}" for line in lines if (m := _FAILED.match(line))]
    if failed:
        detail = "; ".join(failed)
    # mise prints a generic footer after the actionable locked-mode diagnostic.
    locked = next(
        (line for line in reversed(lines) if "No lockfile URL found" in line), ""
    )
    if locked:
        detail = f"{locked.strip()} (check mise.lock)"
    return "", f"mise {args[1]} exited {result.returncode}: {detail}"


def _find_mise(home: Path) -> str | None:
    search = (
        *os.get_exec_path(),
        str(home / ".local/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
    )
    mise = shutil.which("mise", path=os.pathsep.join(search))
    return None if mise is None else str(Path(mise).absolute())


def install_pins(top: Path, home: Path) -> str:
    """Run `mise install` in a checkout; return why it failed, or an empty string."""
    mise = _find_mise(home)
    if mise is None:
        return "mise not found"
    return _run_mise([mise, "install"], top, 600)[1]


def _install_with_mise(
    name: str, spec: str, top: Path, home: Path, shims: Path
) -> tuple[str, str]:
    mise = _find_mise(home)
    if mise is None:
        return "", "mise not found"
    _, reason = _run_mise([mise, "install", spec], top, 600)
    if reason:
        return "", reason

    output, problem = _run_mise([mise, "which", name, f"--tool={spec}"], top, 10)
    location = Path(output)
    if (
        location.is_absolute()
        and not location.parent.resolve().is_relative_to(shims)
        and (executable := _executable(location))
    ):
        return executable, ""
    return "", "mise install exited 0: " + (
        problem or "mise which did not return an executable install path"
    )


def resolve(name: str, top: Path, *, unwrapped: bool = False) -> str:
    """Return an absolute executable path or report why it is unavailable."""
    top = top.absolute()
    config = top / "mise.toml"
    key = _KEYS.get(name, name)
    pins: dict[str, str]
    try:
        with config.open("rb") as stream:
            pins = cast("dict[str, str]", tomllib.load(stream).get("tools", {}))
    except FileNotFoundError:
        pins = {}
    pin = pins.get(key)

    # Embedded standalone by install.cli_build; keep stdlib-only.
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    root = Path(os.environ.get("MISE_DATA_DIR") or data / "mise").absolute()
    shims = (root / "shims").resolve()
    reason = ""
    if pin is not None:
        if executable := installed_executable(root, key, pin, name):
            return executable
        executable, reason = _install_with_mise(name, f"{key}@{pin}", top, home, shims)
        if executable:
            return executable

    shim = top / ".bazel_env/bin" / (f"{name}-raw" if unwrapped else name)
    if executable := _executable(shim):
        return executable
    if pin is not None:
        message = (
            f"{name} {pin} (pinned in {config}) is not installed "
            f"and could not be installed: {reason}"
        )
        raise SystemExit(message)

    path = os.pathsep.join(
        directory
        for directory in os.get_exec_path()
        if Path(directory).resolve() != shims
    )
    if executable := shutil.which(name, path=path):
        return str(Path(executable).absolute())
    if executable := _newest_install(root, key, name):
        return executable
    message = f"{name} not found"
    raise SystemExit(message)
