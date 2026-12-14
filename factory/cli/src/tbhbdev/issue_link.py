# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Parse the issue parent and blocker relationship arguments."""

import argparse
import re
from typing import TYPE_CHECKING

from tbhbdev.pull_request import metadata

if TYPE_CHECKING:
    from collections.abc import Callable

VERBS = ("link", "link-sub", "unlink-sub", "block", "unblock")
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


def _non_blank(text: str) -> str:
    if not text.strip():
        message = "must not be blank"
        raise argparse.ArgumentTypeError(message)
    return text


def add_arguments(add_parser: Callable[[str], argparse.ArgumentParser]) -> None:
    """Register link and the legacy relationship verbs."""
    for verb in VERBS:
        parser = add_parser(verb)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument(
            "--request-id", type=_non_blank, help="Reuse the same ID to retry a write."
        )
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
                "--blocked-by",
                dest="blockers",
                action="append",
                metavar="BLOCKER",
                type=local_reference,
                help="Repeat to link more blockers.",
            )
            direction.add_argument(
                "--duplicate-of", metavar="CANONICAL", type=local_reference
            )
            parser.add_argument("--remove", action="store_true")
            parser.set_defaults(blocking=None, second=None)
        else:
            direction.add_argument(
                "--by", "--blocked-by", dest="second", metavar="BLOCKER", type=reference
            )
            direction.add_argument("--blocking", metavar="BLOCKED", type=reference)
