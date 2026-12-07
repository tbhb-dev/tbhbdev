"""Install the repository's check tools for the current account."""

import sys
from pathlib import Path

from tbhbdev.install.model import PROG, InstallError
from tbhbdev.pinned_tools import pins as tool_pins
from tbhbdev.pinned_tools.resolve import resolve
from tbhbdev.repo.location import git
from tbhbdev.support.hook_input import in_tbhb_dev


def _resolve_pins(pins: dict[str, str], top: Path) -> None:
    for key in pins:
        resolve(tool_pins.CHECK_TOOLS[key], top)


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
            _resolve_pins(pins, top)
    except (SystemExit, OSError, TypeError, ValueError) as exc:
        print(f"{PROG}: could not install pinned check tools: {exc}", file=sys.stderr)
        return 1
    return 0


def install_checkout(top: Path) -> None:
    """Install the pinned check tools of a checkout through the resolver."""
    try:
        _resolve_pins(tool_pins.read_pins(top), top)
    except (SystemExit, TypeError, ValueError) as exc:
        raise InstallError(str(exc)) from exc
