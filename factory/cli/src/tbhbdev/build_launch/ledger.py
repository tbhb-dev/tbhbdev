"""Record each build's arm when it starts and join builds into the outcome ledger.

Use ``assign`` before launch to choose the arm from the issue key. Once the
build starts, call ``start`` with the same key and pass ``--ran`` if it ran on
a fallback arm. Run ``join`` nightly with the pull request snapshot from GitHub.
"""

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from tbhbdev.build_launch import arm, outcome


def read_builds(path: Path) -> list[arm.Build]:
    """The builds recorded in PATH, none when it does not exist."""
    if not path.exists():
        return []
    return [arm.Build(**json.loads(line)) for line in path.read_text().splitlines()]


def read_ledger(path: Path) -> list[outcome.Outcome]:
    """The rows of the ledger at PATH, none when it does not exist."""
    if not path.exists():
        return []
    return [
        outcome.Outcome(**json.loads(line)) for line in path.read_text().splitlines()
    ]


def read_pulls(path: Path) -> dict[tuple[str, str], outcome.Pull]:
    """The pull requests in PATH, a JSON list keyed here by repository and branch.

    Each entry has ``repo``, ``branch``, ``state``, ``fix_rounds`` and ``reviews``,
    the last a list of the severities each review round raised.
    """
    return {
        (entry["repo"], entry["branch"]): outcome.Pull(
            entry["state"],
            entry["fix_rounds"],
            tuple(outcome.Review(tuple(review)) for review in entry["reviews"]),
        )
        for entry in json.loads(path.read_text())
    }


def start(args: argparse.Namespace) -> int:
    """Append the new build to the builds file and print the arm it runs on."""
    record = arm.started(args.issue_key, args.run, args.branch, args.repo)
    if args.ran is not None:
        record = replace(record, ran_arm=args.ran)
    with args.builds.open("a") as handle:
        handle.write(record.to_json() + "\n")
    sys.stdout.write(f"{record.ran_arm}\n")
    return 0


def join(args: argparse.Namespace) -> int:
    """Rewrite the ledger with one row for each recorded build."""
    rows = outcome.join(
        read_builds(args.builds), read_pulls(args.pulls), read_ledger(args.ledger)
    )
    staged = args.ledger.with_name(args.ledger.name + ".new")
    staged.write_text(outcome.lines(rows))
    staged.replace(args.ledger)
    return 0


def main(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    choose = commands.add_parser("assign", help="print the assigned arm before launch")
    choose.add_argument("issue_key", metavar="ISSUE_KEY")
    begin = commands.add_parser("start", help="record a build and print its arm")
    begin.add_argument("issue_key", metavar="ISSUE_KEY")
    begin.add_argument("run", metavar="RUN")
    begin.add_argument("--branch", required=True)
    begin.add_argument("--repo", required=True, metavar="OWNER/REPO")
    begin.add_argument("--builds", type=Path, required=True, metavar="FILE")
    begin.add_argument(
        "--ran", choices=arm.ARMS, help="the arm that ran, when not the one assigned"
    )
    nightly = commands.add_parser("join", help="update the outcome ledger")
    nightly.add_argument("--builds", type=Path, required=True, metavar="FILE")
    nightly.add_argument("--pulls", type=Path, required=True, metavar="FILE")
    nightly.add_argument("--ledger", type=Path, required=True, metavar="FILE")
    args = parser.parse_args(argv)
    if args.command == "assign":
        sys.stdout.write(f"{arm.assign(args.issue_key)}\n")
        return 0
    return start(args) if args.command == "start" else join(args)
