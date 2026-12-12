# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""`tbhbdev host version repair`: bring this machine to the latest build of main."""

import argparse
import sys

from tbhbdev.install import command as installer
from tbhbdev.install import version_check


def latest_build() -> str | None:
    """The commit at the head of origin's main, or None when it can't be read."""
    return version_check.latest(version_check.run)


def installed_build() -> str | None:
    """The commit of the `tbhbdev` installed on this machine, or None."""
    here = version_check.local_name()
    return version_check.probe(here, version_check.run, here)[0]


def main(argv: list[str], prog: str) -> int:
    """Install the latest verified build unless this machine runs it already."""
    argparse.ArgumentParser(prog=prog).parse_args(argv)
    target = latest_build()
    if target is None:
        sys.stderr.write(f"{prog}: cannot read the latest build of main\n")
        return 1
    if installed_build() == target:
        sys.stdout.write(f"{target} current\n")
        return 0
    if installer.install_cli([target], prog):
        sys.stderr.write(f"{prog}: installing {target} failed\n")
        return 1
    sys.stdout.write(f"{target} installed\n")
    return 0
