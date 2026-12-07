# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Parse and write issue parent and blocker relationships."""

import argparse
import json
import re
import subprocess  # nosec B404
import sys
from typing import TYPE_CHECKING

from tbhbdev.content import issues as content
from tbhbdev.pull_request import metadata, repository

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

RELATIONSHIP_WRITES = {
    "link-sub": content.link_sub_issue,
    "unlink-sub": content.unlink_sub_issue,
    "block": content.link_dependency,
    "unblock": content.unlink_dependency,
}
VERBS = ("link", *RELATIONSHIP_WRITES)
REFERENCE = "N|#N|OWNER/REPO#N"


def reference(text: str) -> tuple[str, int]:
    """Parse a qualified or hash-prefixed issue reference."""
    repo, _, number = text.partition("#")
    if not re.fullmatch(r"[1-9][0-9]*", number) or (
        repo and not metadata.NAME_WITH_OWNER.fullmatch(repo)
    ):
        message = "expected owner/repo#N or #N"
        raise argparse.ArgumentTypeError(message)
    return repo, int(number)


def local_reference(text: str) -> tuple[str, int]:
    """Parse a relationship reference, also accepting a bare local number."""
    return reference(text if "#" in text else f"#{text}")


def resolve(ref: tuple[str, int], default_repo: str) -> content.IssueRef:
    """Resolve a parsed reference against the command's default repository."""
    repo, number = ref
    owner, name = (repo or default_repo).split("/")
    return content.IssueRef(owner, name, number)


def add_arguments(add_parser: Callable[[str], argparse.ArgumentParser]) -> None:
    """Register link and the legacy relationship verbs."""
    for verb in VERBS:
        parser = add_parser(verb)
        parser.add_argument("--dry-run", action="store_true")
        if verb in {"link-sub", "unlink-sub"}:
            parser.add_argument("first", metavar="PARENT", type=reference)
            parser.add_argument("second", metavar="CHILD", type=reference)
            parser.set_defaults(blocking=None)
            continue

        parser.add_argument(
            "first",
            metavar="ISSUE",
            type=local_reference if verb == "link" else reference,
        )
        direction = parser.add_mutually_exclusive_group(required=True)
        if verb == "link":
            direction.add_argument("--parent", metavar="PARENT", type=local_reference)
            direction.add_argument(
                "--blocked-by", dest="second", metavar="BLOCKER", type=local_reference
            )
            parser.add_argument("--remove", action="store_true")
            parser.set_defaults(blocking=None)
        else:
            direction.add_argument(
                "--by", "--blocked-by", dest="second", metavar="BLOCKER", type=reference
            )
            direction.add_argument("--blocking", metavar="BLOCKED", type=reference)


def write_relationship(args: argparse.Namespace) -> int:
    """Normalize the direction, then send the relationship write to content."""
    verb = args.verb
    first, second = args.first, args.second
    if args.blocking is not None:
        first, second = args.blocking, first
    if verb == "link":
        if args.parent is not None:
            first, second = args.parent, first
            verb = "unlink-sub" if args.remove else "link-sub"
        else:
            verb = "unblock" if args.remove else "block"
    repo = repository.origin_repository() if not first[0] or not second[0] else ""
    try:
        result = RELATIONSHIP_WRITES[verb](
            resolve(first, repo),
            resolve(second, repo),
            caller="tbhbdev issue",
            dry_run=args.dry_run,
        )
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, end="", file=sys.stderr)
        return exc.returncode
    except content.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    if result is not None:
        print(json.dumps(result))
    return 0


def main(argv: Sequence[str], prog: str) -> int:
    """Run an issue relationship command."""
    parser = argparse.ArgumentParser(prog=prog)
    add_arguments(parser.add_subparsers(dest="verb", required=True).add_parser)
    return write_relationship(parser.parse_args(argv))
