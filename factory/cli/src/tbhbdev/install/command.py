"""Run the Git hook and harness installers."""

import argparse
import os
import subprocess  # nosec B404
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.install import cli_build, supervise, version_check
from tbhbdev.install.arguments import build_parser
from tbhbdev.install.check_tools import install_check_tools
from tbhbdev.install.config import install_config
from tbhbdev.install.designs import install_designs_root
from tbhbdev.install.git.hooks import install_git_hooks
from tbhbdev.install.model import HARNESSES
from tbhbdev.install.session import session_start
from tbhbdev.install.shims import (
    install_gh_shim,
    install_next_shim,
    install_ssh_shim,
)
from tbhbdev.install.statusline.pin import install_statusline

if TYPE_CHECKING:
    from tbhbdev.install.hooks import HookProgram


def install_cli(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(
        prog=prog, description="Install a verified CLI build."
    )
    parser.add_argument("revision", help="full commit SHA")
    args = parser.parse_args(argv)
    return subprocess.run(  # nosec B603
        ["/bin/sh", "-c", cli_build.script(args.revision, version_check.REPO_URL)],
        check=False,
    ).returncode


def install_supervise(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(
        prog=prog, description="Run a loop, one pass at a time, on the live install."
    )
    parser.add_argument("--interval", type=float, default=60, help="seconds")
    parser.add_argument("command", nargs="+", help="tbhbdev arguments of one pass")
    args = parser.parse_args(argv)
    return supervise.run(args.command, args.interval)


def main(argv: list[str], prog: str) -> int:
    """Install the hooks, or preview every change for a manual dry run."""
    if argv[:1] == ["cli"]:
        return install_cli(argv[1:], f"{prog} cli")
    if argv[:1] == ["supervise"]:
        return install_supervise(argv[1:], f"{prog} supervise")
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    env = os.environ
    if args.hook:
        return session_start(env)
    if args.hooks_only:
        # `install cli` runs this from the new build, so it also moves the Go
        # binary to the release that build pins. A release that is not published
        # yet only warns: it must not stop that build from going live.
        install_next_shim(dry_run=False)
        return install_harness_hooks(dry_run=False, refresh=True)
    status = install_check_tools(dry_run=args.dry_run)
    status |= install_git_hooks(None, dry_run=args.dry_run)
    status |= install_gh_shim(dry_run=args.dry_run)
    status |= install_ssh_shim(dry_run=args.dry_run)
    status |= install_next_shim(dry_run=args.dry_run)
    status |= install_harness_hooks(dry_run=args.dry_run)
    status |= install_statusline(env, dry_run=args.dry_run)
    status |= install_designs_root(dry_run=args.dry_run)
    return status


def install_harness_hooks(*, dry_run: bool, refresh: bool = False) -> int:
    # Keep using the live symlink when an upgrade refreshes hooks from a build.
    live = Path.home() / ".local/bin/tbhbdev"
    entry = Path(sys.argv[0])
    program: HookProgram
    if live.is_file():
        program = str(live.absolute())
    elif entry.name == "tbhbdev":
        program = str(entry.absolute())
    else:
        program = (sys.executable, "-I", "-m", "tbhbdev")
    status = 0
    for harness in HARNESSES:
        status |= install_config(
            harness,
            os.environ,
            dry_run=dry_run,
            refresh=refresh,
            program=program,
        )
    return status
