"""Run the Git hook and harness installers."""

import argparse
import os
import subprocess  # nosec B404
from pathlib import Path

from tbhbdev.install import cli_build, version_check
from tbhbdev.install.arguments import build_parser
from tbhbdev.install.check_tools import install_check_tools
from tbhbdev.install.config import install_config
from tbhbdev.install.files import migrate_state
from tbhbdev.install.git.hooks import install_git_hooks, migrate_managed_clones
from tbhbdev.install.model import HARNESSES
from tbhbdev.install.session import session_start
from tbhbdev.install.shims import install_gh_shim, install_ssh_shim
from tbhbdev.install.statusline.pin import install_statusline
from tbhbdev.support.base_dirs import load_base_dirs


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


def main(argv: list[str], prog: str) -> int:
    """Install the hooks, or preview every change for a manual dry run."""
    if argv[:1] == ["cli"]:
        return install_cli(argv[1:], f"{prog} cli")
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    env = os.environ
    if args.hook:
        return session_start(env)
    state = load_base_dirs(env).state_home / "tbhbdev"
    status = migrate_state(state, dry_run=args.dry_run)
    if args.hooks_only:
        status |= migrate_managed_clones(Path.home())
        return status | install_harness_hooks(dry_run=False, refresh=True)
    status |= install_check_tools(dry_run=args.dry_run)
    status |= install_git_hooks(None, dry_run=args.dry_run)
    status |= install_gh_shim(dry_run=args.dry_run)
    status |= install_ssh_shim(dry_run=args.dry_run)
    status |= install_harness_hooks(dry_run=args.dry_run)
    status |= install_statusline(env, dry_run=args.dry_run)
    return status


def install_harness_hooks(*, dry_run: bool, refresh: bool = False) -> int:
    status = 0
    for harness in HARNESSES:
        status |= install_config(harness, os.environ, dry_run=dry_run, refresh=refresh)
    return status
