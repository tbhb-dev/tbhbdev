"""Run the Git hook and harness installers."""

import argparse
import os
import subprocess  # nosec B404

from tbhbdev.install import cli_build, version_check
from tbhbdev.install.arguments import build_parser
from tbhbdev.install.check_tools import install_check_tools
from tbhbdev.install.config import install_config
from tbhbdev.install.git.hooks import install_git_hooks
from tbhbdev.install.model import CLAUDE, HARNESSES
from tbhbdev.install.session import session_start
from tbhbdev.install.shims import install_gh_shim, install_ssh_shim
from tbhbdev.install.statusline.pin import install_statusline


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
    status = 0
    if not args.hooks_only:
        status |= install_check_tools(dry_run=args.dry_run)
        status |= install_git_hooks(None, dry_run=args.dry_run)
        status |= install_gh_shim(dry_run=args.dry_run)
        status |= install_ssh_shim(dry_run=args.dry_run)
    for harness in HARNESSES:
        status |= install_config(harness, env, dry_run=args.dry_run)
        if harness == CLAUDE and not args.hooks_only:
            status |= install_statusline(env, dry_run=args.dry_run)
    return status
