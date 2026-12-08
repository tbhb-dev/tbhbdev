"""CLI parser and runner for Decision ruling lifecycle commands."""

import argparse
import json
import subprocess  # nosec B404
import sys
from typing import TYPE_CHECKING, NoReturn, override

from tbhbdev.content import issue_decisions, issue_read
from tbhbdev.content.issue_decisions import DecisionOptions
from tbhbdev.content_model import Json, Refused
from tbhbdev.userconfig import ConfigError

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.content.issue_client import IssueRef

_VERBS = frozenset({"supersede", "amend", "withdraw", "expire"})


class _UsageError(Exception):
    """Invalid command-line usage."""


class _Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise argparse.ArgumentTypeError(msg)
    return raw


def _require_ref(raw: str) -> IssueRef:
    ref = issue_read.qualified_ref(raw)
    if ref is None:
        msg = f"expected owner/repo#N, got {raw!r}"
        raise _UsageError(msg)
    return ref


def handles(argv: list[str]) -> bool:
    """Return whether argv invokes a Decision lifecycle write verb."""
    return bool(
        argv
        and (
            argv[0] in _VERBS
            or (argv[0] == "decision" and len(argv) > 1 and argv[1] in _VERBS)
        )
    )


def _dispatch_cli(
    args: argparse.Namespace,
    handlers: tuple[
        Callable[..., Json],
        Callable[..., Json],
        Callable[..., Json],
        Callable[..., Json],
    ],
) -> Json:
    supersede_fn, amend_fn, withdraw_fn, expire_fn = handlers
    target = _require_ref(args.id)
    opts = DecisionOptions(
        actor=getattr(args, "actor", "@tbhb"),
        dry_run=args.dry_run,
        request_id=args.request_id,
    )
    if args.verb in {"supersede", "amend"}:
        fn = supersede_fn if args.verb == "supersede" else amend_fn
        return fn(
            target,
            _require_ref(args.by),
            reason=args.reason,
            effective_date=args.date,
            opts=opts,
        )
    fn = withdraw_fn if args.verb == "withdraw" else expire_fn
    return fn(target, args.reason, effective_date=args.date, opts=opts)


def main(
    argv: list[str],
    prog: str,
    handlers: tuple[
        Callable[..., Json],
        Callable[..., Json],
        Callable[..., Json],
        Callable[..., Json],
    ],
) -> int:
    """Parse and run supersede, amend, withdraw, or expire."""
    sub_argv = argv[1:] if argv[:1] == ["decision"] else argv
    sub_prog = f"{prog} decision" if argv[:1] == ["decision"] else prog
    parser = _Parser(
        prog=sub_prog, description="Amend, supersede, withdraw, or expire a ruling."
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    for verb in sorted(_VERBS):
        cmd = sub.add_parser(verb)
        cmd.add_argument("id", type=_non_blank)
        cmd.add_argument("--date", type=_non_blank, default=None)
        cmd.add_argument("--dry-run", action="store_true")
        cmd.add_argument("--request-id", type=_non_blank, default=None)
        if verb in {"supersede", "amend"}:
            cmd.add_argument("--by", required=True, type=_non_blank)
            cmd.add_argument("--reason", default="")
        else:
            cmd.add_argument("--reason", required=True, type=_non_blank)
            cmd.add_argument("--actor", type=_non_blank, default="@tbhb")
    try:
        out = _dispatch_cli(parser.parse_args(sub_argv), handlers)
    except (_UsageError, argparse.ArgumentTypeError, Refused, ConfigError) as exc:
        print(f"{sub_prog}: {exc}", file=sys.stderr)
        return 1 if isinstance(exc, Refused) else 64
    except (
        ValueError,
        TypeError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"{sub_prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 0


_ = issue_decisions
