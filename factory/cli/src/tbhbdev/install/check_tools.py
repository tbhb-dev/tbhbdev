"""Install the repository's check tools for the current account."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from tbhbdev.alpha.agent.host_tools import account_path
from tbhbdev.install.model import PROG, InstallError
from tbhbdev.pinned_tools import pins as tool_pins
from tbhbdev.pinned_tools.resolve import resolve
from tbhbdev.repo.location import git, in_tbhb_dev


def install_check_tools(*, dry_run: bool) -> int:
    code, root = git("rev-parse", "--show-toplevel")
    if code or not in_tbhb_dev(Path(root)):
        return 0
    top = Path(root)
    try:
        pins = tool_pins.read_pins(top)
        if dry_run:
            if len(tool_pins.installed_tools(pins, Path.home())) < len(pins):
                print("would install pinned check tools")
        else:
            for key in pins:
                resolve(tool_pins.CHECK_TOOLS[key], top)
    except (SystemExit, OSError, TypeError, ValueError) as exc:
        print(f"{PROG}: could not install pinned check tools: {exc}", file=sys.stderr)
        return 1
    return 0


def install_checkout(
    top: Path, directory: Path, mismatches: tuple[str, ...] | None
) -> None:
    """Install a checkout's pins and link the requested tools in directory.

    Only worktree preparation uses this; the account install leaves links alone.
    """
    try:
        pins = tool_pins.read_pins(top)
    except (TypeError, ValueError) as exc:
        raise InstallError(str(exc)) from exc
    specs = {key: f"{key}@{version}" for key, version in pins.items()}
    search = os.pathsep.join((*os.get_exec_path(), *account_path(str(Path.home()))))
    env = os.environ | {"PATH": search}
    done = tool_pins.tool_command(
        ["mise", "install", *specs.values()], env=env, cwd=top, timeout=600
    )
    if done.returncode:
        message = "mise install failed. Check the repository's mise configuration."
        raise InstallError(message)
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as staging:
        for key in specs if mismatches is None else mismatches:
            name = tool_pins.CHECK_TOOLS[key]
            result = tool_pins.tool_command(
                ["mise", "which", name, f"--tool={specs[key]}"], env=env, cwd=top
            )
            source = Path(result.stdout.strip())
            if result.returncode or not source.is_absolute():
                message = f"mise could not locate {specs[key]}"
                raise InstallError(message)
            (Path(staging) / name).symlink_to(source)
        for link in Path(staging).iterdir():
            link.replace(directory / link.name)
