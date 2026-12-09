"""Parse and run the commands that change a Decision ruling."""

import argparse
import json
from argparse import ArgumentTypeError
from datetime import date
from typing import TYPE_CHECKING
from uuid import uuid4

from tbhbdev.content import issues as content
from tbhbdev.content.issue import read as issue_read
from tbhbdev.content.issue.decision_validity import Change

if TYPE_CHECKING:
    from collections.abc import Callable

VERBS = frozenset({"supersede", "amend", "withdraw", "expire"})


def _day(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        msg = f"expected a YYYY-MM-DD date, got {raw!r}"
        raise ArgumentTypeError(msg) from None


def add_arguments(
    add_parser: Callable[[str], argparse.ArgumentParser],
    text: Callable[[str], str],
) -> None:
    """Register the supersede, amend, withdraw, and expire commands."""
    for verb in sorted(VERBS):
        parser = add_parser(verb)
        parser.add_argument("id", type=text)
        if verb in {"supersede", "amend"}:
            parser.add_argument("--by", required=True, type=text)
        parser.add_argument("--reason", required=True, type=text)
        parser.add_argument("--effective", required=True, type=_day)
        parser.add_argument("--request-id", type=text, default=None)
        parser.set_defaults(handler=run)


def _ref(source: str) -> content.IssueRef:
    if (ref := issue_read.qualified_ref(source)) is None:
        msg = f"expected owner/repo#N, got {source!r}"
        raise ArgumentTypeError(msg)
    return ref


def run(args: argparse.Namespace) -> str:
    """Change the ruling and return the JSON receipt."""
    by = getattr(args, "by", None)
    change = Change(
        args.verb,
        _ref(args.id),
        _ref(by) if by else None,
        args.effective,
        args.reason,
        args.request_id or uuid4().hex,
    )
    return json.dumps(content.change_decision(change))
