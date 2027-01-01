# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Define the pull request command-line arguments."""

import argparse
from pathlib import Path

from tbhbdev.identity.models import ANTIGRAVITY, CLAUDE, CODEX
from tbhbdev.pull_request.draft import DRAFT


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """The command line."""
    parser = argparse.ArgumentParser(
        prog=prog, description="Check a PR draft and open the PR."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("hook").add_argument("harness", choices=[CLAUDE, CODEX, ANTIGRAVITY])
    ready_help = (
        "ready N [N...]: mark ready, then turn on auto-merge or queue; also for one"
        " already ready, such as one marked ready on GitHub's website"
    )
    sub.add_parser("ready", help=ready_help, description=ready_help).add_argument(
        "pr", type=int, nargs="+"
    )
    sub.add_parser("rebase").add_argument("pr", type=int, nargs="+")
    again = sub.add_parser("rerun")
    again.add_argument("pr", type=int)
    again.add_argument("--stuck", action="store_true")
    retitle = sub.add_parser("retitle", help="retitle N TITLE: change only the title")
    retitle.add_argument("pr", type=int)
    retitle.add_argument("title")
    sub.add_parser("delete-branch").add_argument("pr", type=int)
    orphan = sub.add_parser(
        "delete-orphan-branch",
        help="delete an origin branch with no pull request; needs a managed run"
        " (TBHBDEV_RUN_NAME) or the operator",
    )
    orphan.add_argument("branch")
    orphan.add_argument("--expect", required=True, metavar="SHA")
    sub.add_parser(
        "reopen", help="reopen N: reopen a closed pull request"
    ).add_argument("pr", type=int)
    sub.add_parser(
        "update-branch", help="update-branch N: merge the base into the PR branch"
    ).add_argument("pr", type=int)
    sub.add_parser("checks").add_argument("pr", type=int)
    # `tbhbdev pr close` runs in close.py before this parser sees it, so
    # this entry only lists the verb in --help.
    sub.add_parser("close", help="close N --reason TEXT: close a pull request")
    for name in ("check", "create", "edit"):
        one = sub.add_parser(name)
        if name == "edit":
            one.add_argument("draft", type=Path)
        else:
            one.add_argument("draft", nargs="?", type=Path, default=DRAFT)
        if name == "create":
            one.add_argument("--dry-run", action="store_true")
            one.add_argument(
                "--issue",
                metavar="OWNER/REPO#N",
                help="link an issue without closing it (default: TBHBDEV_ISSUE)",
            )
        if name == "edit":
            one.add_argument("--pr", type=int, required=True)
            one.add_argument(
                "--issue",
                metavar="OWNER/REPO#N",
                help="link an issue without closing it",
            )
    return parser
